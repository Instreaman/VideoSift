using System.Text;

namespace VideoSift.Desktop.Data;

internal static class NoteExport
{
    public static string Render(StudyNote note, Func<string, string> word)
    {
        var output = new StringBuilder().AppendLine(note.Title).AppendLine(note.VideoId);
        foreach (var p in note.Passages)
        {
            output.AppendLine().AppendLine(p.Body).AppendLine(word(p.Origin));
            if (p.Confidence is { } confidence) output.AppendLine($"{word("Confidence")} {confidence:P0}");
            if (p.Uncertainty != null) output.AppendLine(p.Uncertainty);
            foreach (var field in p.Fields)
            {
                output.AppendLine($"{word(field.Kind)}  {field.Text}");
                if (field.Answer != null) output.AppendLine(field.Answer);
            }
            foreach (var c in p.Citations) output.AppendLine($"{c.Range}  {c.Quote}");
        }
        return output.ToString();
    }

    public static async Task WriteAsync(string path, string body, CancellationToken token)
    {
        var parent = Path.GetDirectoryName(Path.GetFullPath(path))!;
        var temp = Path.Combine(parent, $".videosift-{Guid.NewGuid():N}.tmp");
        try
        {
            await using (var output = new FileStream(temp, FileMode.CreateNew, FileAccess.Write, FileShare.None, 8192, true))
            {
                await output.WriteAsync(Encoding.UTF8.GetBytes(body), token);
                await output.FlushAsync(token);
            }
            token.ThrowIfCancellationRequested();
            File.Move(temp, path, true);
        }
        finally { File.Delete(temp); }
    }
}
