using System.Diagnostics;
using System.Text.Json;

namespace VideoSift.Desktop.Data;

internal static class OriginalFile
{
    internal static readonly string[] Extensions = [".mp4", ".m4v", ".mov", ".mkv", ".webm", ".avi", ".wmv"];

    internal static bool HasContentId(string id) => id.Length == 70 &&
        id.StartsWith("video_", StringComparison.Ordinal) &&
        id.AsSpan(6).IndexOfAnyExcept("0123456789abcdef") < 0;

    internal static async Task<bool> MatchesAsync(string path, string id, CancellationToken token)
    {
        string core = Path.GetFullPath(Path.Combine(AppContext.BaseDirectory, "..", "videosift.exe"));
        var start = new ProcessStartInfo(core)
        {
            UseShellExecute = false,
            CreateNoWindow = true,
            RedirectStandardOutput = true,
            RedirectStandardError = true,
            ArgumentList = { "video-id", "--", path }
        };
        using var process = Process.Start(start) ?? throw new IOException();
        try
        {
            var output = process.StandardOutput.ReadToEndAsync(token);
            var errors = process.StandardError.ReadToEndAsync(token);
            await Task.WhenAll(output, errors, process.WaitForExitAsync(token));
            if (process.ExitCode != 0) throw new IOException();
            using var doc = JsonDocument.Parse(await output);
            return doc.RootElement.GetProperty("video_id").GetString() == id;
        }
        finally { if (!process.HasExited) process.Kill(entireProcessTree: true); }
    }
}
