using System.IO.Pipes;
using System.Net.Sockets;
using System.Text;
using System.Text.Json;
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
            await using (stream)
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
        }

        async Task Exercise(CoreClient core, Task server)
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
            await server;
        }

        if (OperatingSystem.IsWindows())
        {
            string name = "VideoSift-test-" + Guid.NewGuid().ToString("N");
            using var pipe = new NamedPipeServerStream(name, PipeDirection.InOut, 1, PipeTransmissionMode.Byte, PipeOptions.Asynchronous | PipeOptions.CurrentUserOnly);
            async Task Server() { await pipe.WaitForConnectionAsync(token); await Serve(pipe); }
            await Exercise(new CoreClient(t => CoreClient.ConnectPipeAsync(name, t)), Server());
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
                async Task Server() => await Serve(new NetworkStream(await listener.AcceptAsync(token), true));
                await Exercise(new CoreClient(t => CoreClient.ConnectUnixAsync(dir.FullName, t)), Server());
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
