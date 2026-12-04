using System.Buffers;
using System.IO.Pipes;
using System.Net.Sockets;
using System.Runtime.InteropServices;
using System.Security.Principal;
using System.Text.Json;
using System.Text.RegularExpressions;

namespace VideoSift.Desktop.Data;

public sealed record CoreTask(string Id, string State, string Stage, int Attempt, string Mode, string? Error);
public sealed record TaskProgress(string Stage, long Completed, long? Total);
public sealed record TaskReply(CoreTask Task, IReadOnlySet<string> Capabilities, TaskProgress? Progress);

internal sealed class CoreRejection(long code, string? category, bool recoverable, IReadOnlySet<string>? capabilities)
    : Exception("Core rejected the request")
{
    public long Code { get; } = code;
    public string? Category { get; } = category;
    public bool Recoverable { get; } = recoverable;
    public IReadOnlySet<string>? Capabilities { get; } = capabilities;
}

public sealed partial class CoreClient
{
    private const int FrameLimit = 1048576;
    private static readonly string[] Methods = ["task.get", "task.pause", "task.cancel", "task.resume"];
    private readonly Func<CancellationToken, Task<Stream>> connect;

    public CoreClient() : this(ConnectLocalAsync) { }
    internal CoreClient(Func<CancellationToken, Task<Stream>> connect) => this.connect = connect;

    [GeneratedRegex(@"\A[A-Za-z0-9_-]{1,128}\z", RegexOptions.CultureInvariant)]
    private static partial Regex Identifier();

    private static async Task<Stream> ConnectLocalAsync(CancellationToken token)
    {
        if (OperatingSystem.IsWindows())
            return await ConnectPipeAsync("VideoSift.Core", token).ConfigureAwait(false);
        if (!OperatingSystem.IsLinux()) throw new PlatformNotSupportedException();
        string? runtime = Environment.GetEnvironmentVariable("XDG_RUNTIME_DIR");
        if (runtime == null || !Path.IsPathFullyQualified(runtime)) throw new IOException("Private endpoint unavailable");
        return await ConnectUnixAsync(Path.Combine(runtime, "videosift"), token).ConfigureAwait(false);
    }

    internal static async Task<Stream> ConnectPipeAsync(string name, CancellationToken token)
    {
        if (!OperatingSystem.IsWindows()) throw new PlatformNotSupportedException();
        var pipe = new NamedPipeClientStream(".", name, PipeDirection.InOut,
            PipeOptions.Asynchronous, TokenImpersonationLevel.Anonymous);
        try
        {
            await pipe.ConnectAsync(token).ConfigureAwait(false);
            // The core owns the pipe as TokenUser. An elevated token's default owner can be a group.
            using var identity = WindowsIdentity.GetCurrent();
            var owner = pipe.GetAccessControl().GetOwner(typeof(SecurityIdentifier));
            if (identity.User == null || !identity.User.Equals(owner))
                throw new UnauthorizedAccessException("Private endpoint owner mismatch");
            return pipe;
        }
        catch { await pipe.DisposeAsync(); throw; }
    }

    internal static async Task<Stream> ConnectUnixAsync(string dir, CancellationToken token)
    {
        if (!OperatingSystem.IsLinux()) throw new PlatformNotSupportedException();
        var file = Path.Combine(dir, "core.sock");
        const UnixFileMode privateDir = UnixFileMode.UserRead | UnixFileMode.UserWrite | UnixFileMode.UserExecute;
        if (new DirectoryInfo(dir).LinkTarget != null || new FileInfo(file).LinkTarget != null ||
            File.GetUnixFileMode(dir) != privateDir || File.GetUnixFileMode(file) != (UnixFileMode.UserRead | UnixFileMode.UserWrite))
            throw new IOException("Private endpoint unavailable");
        var socket = new Socket(AddressFamily.Unix, SocketType.Stream, ProtocolType.Unspecified);
        try
        {
            await socket.ConnectAsync(new UnixDomainSocketEndPoint(file), token).ConfigureAwait(false);
            // SO_PEERCRED returns the credentials of the process at connect time (Linux).
            byte[] credentials = new byte[12];
            if (socket.GetRawSocketOption(1, 17, credentials) != credentials.Length ||
                BitConverter.ToUInt32(credentials, 4) != GetEffectiveUser()) throw new IOException("Unexpected peer");
            return new NetworkStream(socket, ownsSocket: true);
        }
        catch { socket.Dispose(); throw; }
    }

    [DllImport("libc", EntryPoint = "geteuid")]
    private static extern uint GetEffectiveUser();

    public async Task<TaskReply> RequestAsync(string method, string taskId, CancellationToken token)
    {
        if (!Identifier().IsMatch(taskId) || !Methods.Contains(method)) throw new ArgumentException("Invalid request");
        using var startup = CancellationTokenSource.CreateLinkedTokenSource(token);
        startup.CancelAfter(TimeSpan.FromSeconds(5));
        await using var stream = await connect(startup.Token).ConfigureAwait(false);
        using var reader = new Frames(stream);
        var hello = await ExchangeAsync(stream, reader, "system.handshake",
            new { protocol_version = "0.1.0", task_id = (string?)null, client_name = "desktop", capabilities = Methods }, startup.Token).ConfigureAwait(false);
        var handshake = ReadResult(hello, null, null);
        if (!handshake.TryGetProperty("server_name", out var name) || name.GetString() != "core")
            throw new InvalidDataException("Unexpected handshake");
        var capabilities = handshake.GetProperty("capabilities").EnumerateArray().Select(x => x.GetString()!).ToHashSet(StringComparer.Ordinal);
        if (!capabilities.Contains(method)) throw new NotSupportedException("Core capability unavailable");
        using var deadline = CancellationTokenSource.CreateLinkedTokenSource(token);
        deadline.CancelAfter(TimeSpan.FromSeconds(10));
        TaskProgress? progress = null;
        var response = await ExchangeAsync(stream, reader, method, new { protocol_version = "0.1.0", task_id = taskId }, deadline.Token, update =>
        {
            if (update.GetProperty("task_id").GetString() != taskId) return;
            long done = SharedContracts.ReadInteger(update.GetProperty("completed"));
            var total = update.GetProperty("total");
            long? count = total.ValueKind == JsonValueKind.Null ? null : SharedContracts.ReadInteger(total);
            if (done > count) throw new InvalidDataException("Invalid progress");
            progress = new(update.GetProperty("stage").GetString()!, done, count);
        }).ConfigureAwait(false);
        var result = ReadResult(response, taskId, capabilities);
        if (!result.TryGetProperty("state", out var state) || result.GetProperty("task_id").GetString() != taskId)
            throw new InvalidDataException("Unexpected task");
        var error = result.GetProperty("error");
        return new(new(taskId, state.GetString()!, result.GetProperty("stage").GetString()!, checked((int)SharedContracts.ReadInteger(result.GetProperty("attempt"))),
            result.GetProperty("mode").GetString()!, error.ValueKind == JsonValueKind.Null ? null : error.GetProperty("code").ToString()), capabilities, progress);
    }

    private static async Task<JsonElement> ExchangeAsync(Stream stream, Frames reader, string method, object parameters, CancellationToken token,
        Action<JsonElement>? onProgress = null)
    {
        string id = Guid.NewGuid().ToString("N");
        byte[] bytes = JsonSerializer.SerializeToUtf8Bytes(new { jsonrpc = "2.0", id, method, @params = parameters });
        await stream.WriteAsync(bytes, token).ConfigureAwait(false);
        await stream.WriteAsync("\n"u8.ToArray(), token).ConfigureAwait(false);
        await stream.FlushAsync(token).ConfigureAwait(false);
        while (true)
        {
            var value = await reader.NextAsync(token).ConfigureAwait(false);
            SharedContracts.Validate(value, rpc: true);
            if (!value.TryGetProperty("id", out var responseId) && value.TryGetProperty("method", out var eventMethod))
            {
                if (eventMethod.GetString() == "task.progress") onProgress?.Invoke(value.GetProperty("params"));
                continue;
            }
            if (responseId.ValueKind != JsonValueKind.String || responseId.GetString() != id) throw new InvalidDataException("Unexpected reply");
            return value;
        }
    }

    private static JsonElement ReadResult(JsonElement response, string? taskId, IReadOnlySet<string>? capabilities)
    {
        if (response.TryGetProperty("result", out var result)) return result;
        if (!response.TryGetProperty("error", out var error)) throw new InvalidDataException("Expected a response");
        long code = SharedContracts.ReadInteger(error.GetProperty("code"));
        if (!error.TryGetProperty("data", out var data)) throw new CoreRejection(code, null, false, capabilities);
        string? owner = data.GetProperty("task_id").GetString();
        if ((owner != null && owner != taskId) || data.GetProperty("message").GetString() != error.GetProperty("message").GetString())
            throw new InvalidDataException("Inconsistent error response");
        throw new CoreRejection(code, data.GetProperty("code").GetString(), data.GetProperty("recoverable").GetBoolean(), capabilities);
    }

    private sealed class Frames(Stream stream) : IDisposable
    {
        private readonly byte[] buffer = ArrayPool<byte>.Shared.Rent(8192);
        private int index, end;

        public async Task<JsonElement> NextAsync(CancellationToken token)
        {
            using var frame = new MemoryStream();
            while (true)
            {
                token.ThrowIfCancellationRequested();
                if (index == end)
                {
                    end = await stream.ReadAsync(buffer.AsMemory(0, 8192), token).ConfigureAwait(false);
                    index = 0;
                    if (end == 0) throw new EndOfStreamException();
                }
                int lf = Array.IndexOf(buffer, (byte)'\n', index, end - index);
                int length = (lf < 0 ? end : lf) - index;
                if (frame.Length + length >= FrameLimit) throw new InvalidDataException("Frame too large");
                frame.Write(buffer, index, length);
                index += length;
                if (lf < 0) continue;
                index++;
                using var doc = JsonDocument.Parse(frame.ToArray(), new JsonDocumentOptions { MaxDepth = 32, AllowDuplicateProperties = false });
                return doc.RootElement.Clone();
            }
        }

        public void Dispose() => ArrayPool<byte>.Shared.Return(buffer, clearArray: true);
    }
}
