using System.Text;
using System.Text.Json;
using VideoSift.Desktop.Data;
using VideoSift.Desktop.ViewModels;
using Xunit;

namespace VideoSift.Desktop.Tests;

public sealed class StudyNoteTests
{
    internal static byte[] Fixture(string name, bool valid = true)
    {
        using var doc = JsonDocument.Parse(File.ReadAllBytes(Path.Combine(AppContext.BaseDirectory, "fixtures", valid ? "valid.json" : "invalid.json")));
        var fixture = doc.RootElement.EnumerateArray().Single(row => row.GetProperty("name").GetString() == name);
        return Encoding.UTF8.GetBytes(fixture.GetProperty("instance").GetRawText());
    }

    [Fact]
    public async Task ReadsAndExportsSharedCoreResultWithItsActualQuoteAndTime()
    {
        var note = await StudyNote.ReadAsync(new MemoryStream(Fixture("cited_formula_note")), TestContext.Current.CancellationToken);
        var item = Assert.Single(note.Passages);
        Assert.Equal("formula", Assert.Single(item.Fields).Kind);
        Assert.Equal("00:00.000–00:00.100", Assert.Single(item.Citations).Range);
        string text = NoteExport.Render(note, s => s);
        Assert.Contains("00:00.000–00:00.100  x+y", text);
        Assert.Contains("Synthetic equation", text);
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
