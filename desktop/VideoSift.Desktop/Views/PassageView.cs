using Avalonia;
using Avalonia.Automation;
using Avalonia.Controls;
using Avalonia.Input.Platform;
using Avalonia.Media;
using Avalonia.VisualTree;
using VideoSift.Desktop.Data;

namespace VideoSift.Desktop.Views;

public sealed class PassageView : StackPanel
{
    public PassageView()
    {
        Spacing = 8;
        Margin = new Thickness(4, 8);
        DataContextChanged += (_, _) => Refresh();
    }

    internal void Refresh()
    {
        Children.Clear();
        if (DataContext is not Passage p) return;
        var meta = new List<string> { App.Word(p.Origin) };
        if (p.Confidence is { } confidence) meta.Add($"{App.Word("Confidence")} {confidence:P0}");
        Children.Add(new TextBlock { Text = string.Join(" · ", meta), Classes = { "muted" } });
        // The extractive provider returns some typed fields verbatim in the summary.
        // Keep distinct narrative, but present a repeated field only once.
        bool covered = p.Fields.Any(field => field.Kind is "formula" or "step" or "code" or "command" &&
            (p.Body == field.Text || p.Body == $"{App.Word(field.Kind)}：{field.Text}"));
        if (!covered) Children.Add(new MarkdownView { Source = p.Body });
        if (p.Uncertainty != null) Children.Add(new TextBlock { Text = $"{App.Word("Uncertainty")} · {p.Uncertainty}", TextWrapping = TextWrapping.Wrap });
        foreach (var field in p.Fields)
        {
            Children.Add(new TextBlock { Text = App.Word(field.Kind), FontWeight = FontWeight.SemiBold });
            var text = new SelectableTextBlock { Text = field.Text, TextWrapping = TextWrapping.Wrap };
            if (field.Kind is "code" or "command" or "formula") text.FontFamily = FontFamily.Parse("Consolas,DejaVu Sans Mono,monospace");
            Children.Add(text);
            if (field.Answer != null && field.Answer != p.Body) Children.Add(new SelectableTextBlock { Text = field.Answer, TextWrapping = TextWrapping.Wrap });
            if (field.Kind == "code")
            {
                var copy = new Button { Content = App.Word("Copy") };
                copy.Click += async (_, _) =>
                {
                    try
                    {
                        var clipboard = TopLevel.GetTopLevel(this)?.Clipboard;
                        if (clipboard != null) { await clipboard.SetTextAsync(field.Text); copy.Content = App.Word("Copied"); }
                    }
                    catch (Exception e) when (e is IOException or InvalidOperationException or UnauthorizedAccessException)
                    { copy.Content = App.Word("ClipboardFailure"); }
                };
                Children.Add(copy);
            }
        }
        var links = new WrapPanel();
        foreach (var citation in p.Citations)
        {
            var link = new Button { Content = citation.Range, Classes = { "citation" } };
            AutomationProperties.SetName(link, $"{App.Word("FocusNote")} {citation.Range}");
            link.Click += async (_, _) =>
            {
                if (this.FindAncestorOfType<LibraryView>() is { } library)
                    await library.OpenCitationAsync(p, citation);
            };
            links.Children.Add(link);
        }
        if (links.Children.Count > 0) Children.Add(links);
    }
}
