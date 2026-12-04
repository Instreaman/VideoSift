using System.IO.Pipes;
using System.Net.Sockets;
using System.Security.AccessControl;
using System.Security.Principal;
using System.Text;
using System.Text.Json;
using System.Text.Json.Nodes;
using VideoSift.Desktop.Data;
using VideoSift.Desktop.ViewModels;
using Xunit;

namespace VideoSift.Desktop.Tests;

public sealed class CoreClientTests
{
    private static async Task<string> RequestId(StreamReader reader, string method, CancellationToken token)
    {
        using var doc = JsonDocument.Parse(await reader.ReadLineAsync(token) ?? throw new EndOfStreamException());
        var value = doc.RootElement;
        SharedContracts.Validate(value, rpc: true);
        Assert.Equal(method, value.GetProperty("method").GetString());
        if (method.StartsWith("task.", StringComparison.Ordinal))
            Assert.Equal("task_demo", value.GetProperty("params").GetProperty("task_id").GetString());
        return value.GetProperty("id").GetString()!;
    }

    private static string Envelope(string id, object result) => JsonSerializer.Serialize(new { jsonrpc = "2.0", id, result }) + "\n";

    [Theory]
    [InlineData("normal")]
    [InlineData("wrong-id")]
    [InlineData("wrong-task")]
    [InlineData("bad-version")]
    [InlineData("no-capability")]
    [InlineData("oversize")]
    [InlineData("partial-eof")]
    [InlineData("bad-progress")]
    public async Task BoundedCoreExchangeUsesPrivateLocalTransport(string scenario)
    {
        using var timeout = CancellationTokenSource.CreateLinkedTokenSource(TestContext.Current.CancellationToken);
        timeout.CancelAfter(TimeSpan.FromSeconds(12));
        var token = timeout.Token;
        async Task Serve(Stream stream)
        {
            using var reader = new StreamReader(stream, Encoding.UTF8, false, leaveOpen: true);
            string handshake = await RequestId(reader, "system.handshake", token);
            var hello = Envelope(handshake, new
            {
                protocol_version = scenario == "bad-version" ? "9.0" : "0.1.0",
                task_id = (string?)null,
                server_name = "core",
                capabilities = scenario == "no-capability" ? Array.Empty<string>() : new[] { "task.cancel" }
            });
            await stream.WriteAsync(Encoding.UTF8.GetBytes(hello), token);
            await stream.FlushAsync(token);
            if (scenario is "bad-version" or "no-capability") return;
            string id = await RequestId(reader, "task.cancel", token);
            using var fixture = JsonDocument.Parse(StudyNoteTests.Fixture("progress_notification"));
            string update = JsonSerializer.Serialize(fixture.RootElement) + "\n";
            if (scenario == "bad-progress") update = update.Replace("\"completed\":2", "\"completed\":11", StringComparison.Ordinal);
            string reply = Envelope(scenario == "wrong-id" ? "other" : id, new
            {
                protocol_version = "0.1.0",
                task_id = scenario == "wrong-task" ? "other" : "task_demo",
                video_id = "video_demo",
                mode = "fast",
                state = "cancel_requested",
                stage = "summarize",
                attempt = 1,
                error = (object?)null
            });
            byte[] payload = Encoding.UTF8.GetBytes(scenario switch
            {
                "oversize" => new string(' ', 1048576),
                "partial-eof" => "{",
                _ => update + reply
            });
            await stream.WriteAsync(payload.AsMemory(0, 1), token);
            await stream.WriteAsync(payload.AsMemory(1), token);
            await stream.FlushAsync(token);
        }

        async Task Exercise(CoreClient core)
        {
            var request = core.RequestAsync("task.cancel", "task_demo", token);
            switch (scenario)
            {
                case "normal":
                    var reply = await request;
                    Assert.Equal("cancel_requested", reply.Task.State);
                    Assert.Equal(new TaskProgress("asr", 2, 10), reply.Progress);
                    break;
                case "no-capability": await Assert.ThrowsAsync<NotSupportedException>(() => request); break;
                case "partial-eof": await Assert.ThrowsAsync<EndOfStreamException>(() => request); break;
                default: await Assert.ThrowsAsync<InvalidDataException>(() => request); break;
            }
        }

        await WithServerAsync(Serve, Exercise, 1, token);
    }

    [Theory]
    [InlineData("100", "quota", "CoreRejectedRecoverable")]
    [InlineData("100.0", "quota", "CoreRejectedRecoverable")]
    [InlineData("1e2", "disconnect", "CoreOffline")]
    [InlineData("100", "standard", "CoreRejected")]
    [InlineData("100", "wrong-task", "CoreInvalid")]
    [InlineData("100", "global-error", "CoreRejected")]
    public async Task TaskPageQueriesPausesResumesAndReportsRejectedOrDisconnectedRequests(
        string number, string failure, string diagnostic)
    {
        using var deadline = CancellationTokenSource.CreateLinkedTokenSource(TestContext.Current.CancellationToken);
        deadline.CancelAfter(TimeSpan.FromSeconds(15));
        var token = deadline.Token;
        string[] methods = ["task.get", "task.pause", "task.resume", "task.pause"];
        string[] states = ["queued", "paused", "queued"];
        string[] capabilities = ["task.get", "task.pause", "task.resume", "task.cancel"];
        int step = 0;
        async Task Serve(Stream stream)
        {
            using var reader = new StreamReader(stream, Encoding.UTF8, false, leaveOpen: true);
            int index = step++;
            string hello = await RequestId(reader, "system.handshake", token);
            string handshake = Envelope(hello, new
            {
                protocol_version = "0.1.0",
                task_id = (string?)null,
                server_name = "core",
                capabilities = index < states.Length ? capabilities : ["task.get", "task.pause"]
            });
            await stream.WriteAsync(Encoding.UTF8.GetBytes(handshake), token);
            string id = await RequestId(reader, methods[index], token);
            if (index < states.Length)
            {
                var integer = JsonSerializer.Deserialize<JsonElement>(number);
                var progress = JsonNode.Parse(StudyNoteTests.Fixture("progress_notification"))!;
                progress["params"]!["completed"] = JsonNode.Parse(number);
                progress["params"]!["total"] = JsonNode.Parse(number);
                string result = Envelope(id, new
                {
                    protocol_version = "0.1.0",
                    task_id = "task_demo",
                    video_id = "video_demo",
                    mode = "fast",
                    state = states[index],
                    stage = "asr",
                    attempt = integer,
                    error = (object?)null
                });
                await stream.WriteAsync(Encoding.UTF8.GetBytes(progress.ToJsonString() + "\n" + result), token);
            }
            else if (failure != "disconnect")
            {
                var error = JsonNode.Parse(StudyNoteTests.Fixture(failure == "standard" ? "parse_error" : "quota_error"))!;
                error["id"] = id;
                if (failure == "standard")
                {
                    error["error"]!["code"] = -32602;
                    error["error"]!["message"] = "Invalid params";
                }
                if (failure == "global-error")
                {
                    error["error"]!["data"]!["task_id"] = null;
                    error["error"]!["data"]!["recoverable"] = false;
                }
                if (failure == "wrong-task") error["error"]!["data"]!["task_id"] = "other";
                await stream.WriteAsync(Encoding.UTF8.GetBytes(error.ToJsonString() + "\n"), token);
            }
        }

        async Task Exercise(CoreClient core)
        {
            var model = new Workspace(core) { TaskId = "task_demo" };
            for (int i = 0; i < states.Length; i++)
            {
                Assert.True(model.CanRequest(methods[i]));
                await model.RequestAsync(methods[i], token);
                Assert.Null(model.Diagnostic);
                var task = Assert.Single(model.Tasks);
                Assert.Same(task, model.SelectedTask);
                Assert.Equal(states[i], task.State);
                Assert.Equal(100, task.Attempt);
                Assert.Equal(new TaskProgress("asr", 100, 100), model.Progress);
            }
            var lastConfirmed = model.SelectedTask;
            await model.RequestAsync(methods[^1], token);
            Assert.Same(lastConfirmed, model.SelectedTask);
            Assert.Equal(diagnostic, model.Diagnostic);
            Assert.Equal(failure switch { "quota" or "global-error" => "1007 (rate_limit)", "standard" => "-32602", _ => null }, model.RpcCode);
            Assert.Equal(failure is "quota" or "global-error" or "standard", model.CanRequest("task.pause"));
            Assert.False(model.CanRequest("task.cancel"));
            Assert.True(model.CanRequest("task.get"));
        }

        await WithServerAsync(Serve, Exercise, methods.Length, token);
        Assert.Equal(methods.Length, step);
    }

    private static async Task WithServerAsync(Func<Stream, Task> serve, Func<CoreClient, Task> exercise,
        int connections, CancellationToken token)
    {
        if (OperatingSystem.IsWindows())
        {
            string name = "VideoSift-test-" + Guid.NewGuid().ToString("N");
            async Task Server()
            {
                for (int n = 0; n < connections; n++)
                {
                    using var identity = WindowsIdentity.GetCurrent();
                    var user = identity.User!;
                    var security = new PipeSecurity();
                    security.SetOwner(user);
                    security.SetAccessRuleProtection(true, false);
                    security.AddAccessRule(new PipeAccessRule(user, PipeAccessRights.FullControl, AccessControlType.Allow));
                    using var pipe = NamedPipeServerStreamAcl.Create(name, PipeDirection.InOut, 1,
                        PipeTransmissionMode.Byte, PipeOptions.Asynchronous, 0, 0, security);
                    await pipe.WaitForConnectionAsync(token);
                    await serve(pipe);
                }
            }
            await Task.WhenAll(Server(), exercise(new CoreClient(t => CoreClient.ConnectPipeAsync(name, t))));
        }
        else if (OperatingSystem.IsLinux())
        {
            var dir = Directory.CreateTempSubdirectory("vs");
            try
            {
                File.SetUnixFileMode(dir.FullName, UnixFileMode.UserRead | UnixFileMode.UserWrite | UnixFileMode.UserExecute);
                string path = Path.Combine(dir.FullName, "core.sock");
                using var listener = new Socket(AddressFamily.Unix, SocketType.Stream, ProtocolType.Unspecified);
                listener.Bind(new UnixDomainSocketEndPoint(path));
                File.SetUnixFileMode(path, UnixFileMode.UserRead | UnixFileMode.UserWrite);
                listener.Listen(1);
                async Task Server()
                {
                    for (int n = 0; n < connections; n++)
                    {
                        using var stream = new NetworkStream(await listener.AcceptAsync(token), true);
                        await serve(stream);
                    }
                }
                await Task.WhenAll(Server(), exercise(new CoreClient(t => CoreClient.ConnectUnixAsync(dir.FullName, t))));
            }
            finally { dir.Delete(true); }
        }
        else throw new PlatformNotSupportedException();
    }

    [Fact]
    public async Task UnavailableCoreDoesNotPublishAnOptimisticTask()
    {
        var model = new Workspace(new CoreClient(_ => throw new IOException("private endpoint"))) { TaskId = "task_1" };
        await model.RequestAsync("task.get", TestContext.Current.CancellationToken);
        Assert.Empty(model.Tasks);
        Assert.Equal("CoreOffline", model.Diagnostic);
        Assert.False(model.CanRequest("task.cancel"));
    }
}
