using System.Text;
using System.Text.Json;
using System.Text.Json.Nodes;
using VideoSift.Desktop.Data;
using VideoSift.Desktop.ViewModels;
using Xunit;

namespace VideoSift.Desktop.Tests;

public sealed class StudyNoteTests
{
    [Fact]
    public void OnlyOriginalContentIdsCanAuthorizePlayback()
    {
        Assert.True(OriginalFile.HasContentId("video_" + new string('a', 64)));
        Assert.False(OriginalFile.HasContentId("video_" + new string('g', 64)));
        Assert.False(OriginalFile.HasContentId("video_example"));
        Assert.False(OriginalFile.HasContentId("file:///somewhere.mp4"));
    }

    internal static byte[] Fixture(string name, bool valid = true)
    {
        using var doc = JsonDocument.Parse(File.ReadAllBytes(Path.Combine(AppContext.BaseDirectory, "fixtures", valid ? "valid.json" : "invalid.json")));
        var fixture = doc.RootElement.EnumerateArray().Single(row => row.GetProperty("name").GetString() == name);
        return Encoding.UTF8.GetBytes(fixture.GetProperty("instance").GetRawText());
    }

    [Theory]
    [InlineData("0", "100")]
    [InlineData("0.0", "100.0")]
    [InlineData("0e2", "1e2")]
    public async Task ReadsAndExportsSharedCoreResultWithItsActualQuoteAndTime(string start, string end)
    {
        var fixture = JsonNode.Parse(Fixture("cited_formula_note"))!;
        var evidence = fixture["citations"]![0]!;
        evidence["start_ms"] = JsonNode.Parse(start);
        evidence["end_ms"] = JsonNode.Parse(end);
        var note = await StudyNote.ReadAsync(new MemoryStream(Encoding.UTF8.GetBytes(fixture.ToJsonString())), TestContext.Current.CancellationToken);
        var item = Assert.Single(note.Passages);
        Assert.Equal("formula", Assert.Single(item.Fields).Kind);
        Assert.Equal("00:00.000–00:00.100", Assert.Single(item.Citations).Range);
        string text = NoteExport.Render(note, s => s);
        Assert.Contains("00:00.000–00:00.100  x+y", text);
        Assert.Contains("Synthetic equation", text);
    }

    [Theory]
    [InlineData("100.5")]
    [InlineData("100.00000000000000000000000000000000001")]
    [InlineData("9007199254740992")]
    public void RejectsFractionalAndOutOfRangeCitationTimes(string token)
    {
        var fixture = JsonNode.Parse(Fixture("cited_formula_note"))!;
        fixture["citations"]![0]!["end_ms"] = JsonNode.Parse(token);
        Assert.Throws<InvalidDataException>(() => StudyNote.Parse(Encoding.UTF8.GetBytes(fixture.ToJsonString())));
    }

    [Theory]
    [InlineData("unknown_note_item")]
    [InlineData("missing_term_full_name")]
    [InlineData("undeclared_citation")]
    public void RejectsInvalidSharedFixtures(string name) =>
        Assert.Throws<InvalidDataException>(() => StudyNote.Parse(Fixture(name, false)));

    [Fact]
    public async Task RefusesOversizeAndDuplicateJsonAndKeepsExistingExportOnCancellation()
    {
        await Assert.ThrowsAsync<InvalidDataException>(() => StudyNote.ReadAsync(new MemoryStream(new byte[StudyNote.MaxBytes + 1]), TestContext.Current.CancellationToken));
        Assert.Throws<JsonException>(() => StudyNote.Parse("{\"x\":1,\"x\":2}"u8.ToArray()));
        var root = Directory.CreateTempSubdirectory();
        try
        {
            var file = Path.Combine(root.FullName, "note.txt");
            await File.WriteAllTextAsync(file, "existing", TestContext.Current.CancellationToken);
            await Assert.ThrowsAnyAsync<OperationCanceledException>(() => NoteExport.WriteAsync(file, "replacement", new CancellationToken(true)));
            Assert.Equal("existing", await File.ReadAllTextAsync(file, TestContext.Current.CancellationToken));
            Assert.Single(root.GetFiles());
        }
        finally { root.Delete(true); }
    }

    [Fact]
    public void SearchMatchesCitationAndClearsStaleSelection()
    {
        var note = StudyNote.Parse(Fixture("cited_formula_note"));
        var workspace = new Workspace();
        workspace.Add(note);
        workspace.Query = "x+y";
        Assert.Same(note, Assert.Single(workspace.Results));
        workspace.Query = "absent";
        Assert.Empty(workspace.Results);
        Assert.Null(workspace.Passage);
        workspace.Query = "";
        Assert.Same(note, workspace.Current);
    }
}
