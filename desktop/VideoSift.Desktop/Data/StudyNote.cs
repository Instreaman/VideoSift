using System.Text.Json;

namespace VideoSift.Desktop.Data;

public sealed record Citation(string Id, long Start, long End, string Quote)
{
    public static string Clock(long ms) => $"{ms / 60000:D2}:{ms / 1000 % 60:D2}.{ms % 1000:D3}";
    public string Range => $"{Clock(Start)}–{Clock(End)}";
}

public sealed record NoteField(string Kind, string Text, string? Answer);
public sealed record Passage(string Id, string Body, string Origin, double? Confidence, string? Uncertainty,
    IReadOnlyList<Citation> Citations, IReadOnlyList<NoteField> Fields);

public sealed record StudyNote(string Title, string TaskId, string VideoId, IReadOnlyList<Passage> Passages)
{
    // The CLI may pretty-print its bounded 256 KiB provider result.
    public const int MaxBytes = 1024 * 1024;

    public static async Task<StudyNote> ReadAsync(Stream stream, CancellationToken token)
    {
        using var buffer = new MemoryStream();
        var chunk = new byte[8192];
        int count;
        while ((count = await stream.ReadAsync(chunk, token).ConfigureAwait(false)) > 0)
        {
            if (buffer.Length + count > MaxBytes) throw new InvalidDataException("Document too large");
            buffer.Write(chunk, 0, count);
        }
        token.ThrowIfCancellationRequested();
        return Parse(buffer.ToArray());
    }

    internal static StudyNote Parse(byte[] bytes)
    {
        using var doc = JsonDocument.Parse(bytes, new JsonDocumentOptions { MaxDepth = 32, AllowDuplicateProperties = false });
        var root = doc.RootElement;
        SharedContracts.Validate(root);
        var summary = root.GetProperty("summary");
        var citations = new Dictionary<string, Citation>(StringComparer.Ordinal);
        foreach (var c in root.GetProperty("citations").EnumerateArray())
        {
            var entry = new Citation(Text(c, "evidence_id"), SharedContracts.ReadInteger(c.GetProperty("start_ms")),
                SharedContracts.ReadInteger(c.GetProperty("end_ms")), Text(c, "quote"));
            if (entry.Start >= entry.End || !citations.TryAdd(entry.Id, entry))
                throw new InvalidDataException("Invalid evidence");
        }
        var declared = summary.GetProperty("evidence_ids").EnumerateArray().Select(e => e.GetString()!).ToHashSet(StringComparer.Ordinal);
        if (!declared.SetEquals(citations.Keys)) throw new InvalidDataException("Evidence inventory mismatch");
        var fields = new Dictionary<string, List<NoteField>>(StringComparer.Ordinal);
        foreach (var n in root.GetProperty("notes").EnumerateArray())
        {
            string id = Text(n, "knowledge_item_id"), kind = Text(n, "kind");
            string value = kind switch { "formula" => "expression", "step" => "instruction", "review_question" => "question", _ => kind };
            string? detail = kind switch { "review_question" => Text(n, "answer"), "term" => Text(n, "full_name"), _ => null };
            if (!fields.TryGetValue(id, out var list)) fields[id] = list = [];
            list.Add(new(kind, Text(n, value), detail));
        }
        var items = new List<Passage>();
        var seen = new HashSet<string>(StringComparer.Ordinal);
        foreach (var item in summary.GetProperty("items").EnumerateArray())
        {
            string id = Text(item, "knowledge_item_id");
            if (!seen.Add(id)) throw new InvalidDataException("Duplicate knowledge item");
            var refs = item.GetProperty("evidence_ids").EnumerateArray().Select(e =>
                citations.TryGetValue(e.GetString()!, out var c) ? c : throw new InvalidDataException("Missing citation")).ToArray();
            var conf = item.GetProperty("confidence");
            items.Add(new(id, Text(item, "text"), Text(item, "origin"), conf.ValueKind == JsonValueKind.Null ? null : conf.GetDouble(),
                item.GetProperty("uncertainty").GetString(), refs, fields.GetValueOrDefault(id) ?? []));
        }
        if (items.Count == 0 || fields.Keys.Any(k => !seen.Contains(k))) throw new InvalidDataException("Missing knowledge item");
        return new(Text(summary, "title"), Text(summary, "task_id"), Text(summary, "video_id"), items);
    }

    private static string Text(JsonElement obj, string key) => obj.GetProperty(key).GetString()!;
}
