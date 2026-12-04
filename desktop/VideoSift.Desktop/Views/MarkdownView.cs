using Avalonia;
using Avalonia.Controls;
using Avalonia.Controls.Documents;
using Avalonia.Input.Platform;
using Avalonia.Media;
using Markdig;
using Markdig.Syntax;
using Markdig.Syntax.Inlines;

namespace VideoSift.Desktop.Views;

/// <summary>Renders the Markdown AST as native controls. No URI or HTML evaluator is installed.</summary>
public sealed class MarkdownView : StackPanel
{
    public static readonly StyledProperty<string?> SourceProperty = AvaloniaProperty.Register<MarkdownView, string?>(nameof(Source));
    public string? Source { get => GetValue(SourceProperty); set => SetValue(SourceProperty, value); }
    private static readonly MarkdownPipeline Pipeline = new MarkdownPipelineBuilder().DisableHtml().Build();

    protected override void OnPropertyChanged(AvaloniaPropertyChangedEventArgs change)
    {
        base.OnPropertyChanged(change);
        if (change.Property == SourceProperty)
        {
            Children.Clear();
            Spacing = 8;
            if (Source is not { Length: > 0 } text) return;
            var doc = Markdown.Parse(text, Pipeline);
            if (doc.Count > 128) Children.Add(Plain(text));
            else foreach (var block in doc) AddBlock(block, 0);
        }
    }

    private static SelectableTextBlock Plain(string value) => new() { Text = value, TextWrapping = TextWrapping.Wrap };
    private void AddBlock(Block block, int depth)
    {
        if (depth > 12) { Children.Add(Plain(Source!.Substring(block.Span.Start, block.Span.Length))); return; }
        switch (block)
        {
            case CodeBlock code:
                string raw = code.Lines.ToString();
                var content = Plain(raw);
                content.FontFamily = FontFamily.Parse("Cascadia Mono,Consolas,DejaVu Sans Mono,monospace");
                Children.Add(content);
                var copy = new Button { Content = App.Word("Copy") };
                copy.Click += async (_, _) =>
                {
                    var clipboard = TopLevel.GetTopLevel(this)?.Clipboard;
                    if (clipboard == null) return;
                    try { await clipboard.SetTextAsync(raw); copy.Content = App.Word("Copied"); }
                    catch (Exception e) when (e is IOException or InvalidOperationException or UnauthorizedAccessException)
                    { copy.Content = App.Word("ClipboardFailure"); }
                };
                Children.Add(copy);
                break;
            case LeafBlock leaf when leaf.Inline != null:
                var text = Plain("");
                if (block is HeadingBlock) { text.FontWeight = FontWeight.SemiBold; text.FontSize = 18; }
                if (block.Parent is ListItemBlock li)
                    text.Inlines!.Add(new Run(li.Parent is ListBlock { IsOrdered: true } list
                        && long.TryParse(list.OrderedStart, out long first) ? $"{first + list.IndexOf(li)}. " : "• "));
                RenderInlines(leaf.Inline, text.Inlines!, 0);
                Children.Add(text);
                break;
            case ContainerBlock container:
                foreach (var child in container) AddBlock(child, depth + 1);
                break;
            default:
                if (block.Span.Length > 0) Children.Add(Plain(Source!.Substring(block.Span.Start, block.Span.Length)));
                break;
        }
    }

    private static void RenderInlines(ContainerInline container, InlineCollection output, int depth)
    {
        foreach (var node in container)
        {
            switch (node)
            {
                case LiteralInline literal: output.Add(new Run(literal.Content.ToString())); break;
                case LineBreakInline: output.Add(new LineBreak()); break;
                case CodeInline code: output.Add(new Run(code.Content) { FontFamily = FontFamily.Parse("Consolas,DejaVu Sans Mono,monospace") }); break;
                case AutolinkInline link: output.Add(new Run(link.Url)); break;
                case ContainerInline inner when depth < 16:
                    Span span = inner is EmphasisInline e ? e.DelimiterCount == 2 ? new Bold() : new Italic() : new Span();
                    RenderInlines(inner, span.Inlines, depth + 1);
                    output.Add(span);
                    break;
                default: output.Add(new Run(node.ToString() ?? "")); break;
            }
        }
    }
}
