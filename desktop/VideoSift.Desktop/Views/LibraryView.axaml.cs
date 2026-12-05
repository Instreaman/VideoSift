using System.ComponentModel;
using Avalonia;
using Avalonia.Controls;
using Avalonia.Interactivity;
using Avalonia.Platform.Storage;
using Avalonia.VisualTree;
using VideoSift.Desktop.Data;
using VideoSift.Desktop.ViewModels;

namespace VideoSift.Desktop.Views;

public partial class LibraryView : UserControl
{
    private Workspace? model;
    private (string Id, string Path)? original;
    private CancellationTokenSource? opening;
    public LibraryView()
    {
        InitializeComponent();
        SizeChanged += (_, _) => ArrangeReader();
        DataContextChanged += (_, _) =>
        {
            if (model != null) model.PropertyChanged -= Changed;
            model = DataContext as Workspace;
            if (model != null) model.PropertyChanged += Changed;
            ArrangeReader();
        };
    }
    private void Changed(object? sender, PropertyChangedEventArgs args)
    {
        if (args.PropertyName is nameof(Workspace.Current) or nameof(Workspace.Evidence))
        {
            opening?.Cancel();
            PlaybackNotice.IsVisible = false;
        }
        if (args.PropertyName is nameof(Workspace.Current) or nameof(Workspace.Layout) or nameof(Workspace.Query)) ArrangeReader();
        if (args.PropertyName == nameof(Workspace.Passage) && model?.Passage is { } passage)
            Article.ScrollIntoView(passage);
    }

    internal void Translate()
    {
        ArrangeReader();
        foreach (var view in Article.GetVisualDescendants().OfType<PassageView>()) view.Refresh();
    }
    private void ArrangeReader()
    {
        if (model == null) return;
        bool reading = model.Layout == ReaderLayout.Reading;
        bool compact = Bounds.Width < 650;
        Mode.SelectedIndex = reading ? 1 : 0;
        IndexPanel.IsVisible = !compact;
        CoursePicker.IsVisible = compact || reading;
        Courses.IsVisible = !reading;
        OutlineList.IsVisible = reading;
        IndexHeading.Text = App.Word(reading ? "Outline" : "Courses");
        Split.ColumnDefinitions = new(compact ? "*" : reading ? "*,200" : "210,*");
        Grid.SetColumn(IndexPanel, reading && !compact ? 1 : 0);
        Grid.SetColumn(ArticlePanel, reading || compact ? 0 : 1);
        ArticlePanel.MaxWidth = reading ? 820 : double.PositiveInfinity;
        ArticlePanel.Padding = new Thickness(reading && !compact ? 24 : 12);
        EmptyNotes.IsVisible = model.Current == null;
        ExportButton.IsEnabled = model.Current != null;
    }
    private void ModeChanged(object? sender, SelectionChangedEventArgs e)
    {
        if (model != null) model.Layout = Mode.SelectedIndex == 1 ? ReaderLayout.Reading : ReaderLayout.Workbench;
    }
    private async void Open(object? sender, RoutedEventArgs e)
    {
        if (TopLevel.GetTopLevel(this) is MainWindow window) await window.PickNoteAsync();
    }
    private async void Export(object? sender, RoutedEventArgs e)
    {
        if (TopLevel.GetTopLevel(this) is MainWindow window) await window.ExportAsync();
    }
    internal void Locate(Passage passage, Citation citation)
    {
        if (model == null) return;
        model.Passage = passage;
        model.Evidence = citation;
        CloseEvidenceButton.Focus();
    }

    private void PlaybackMessage(string key)
    {
        PlaybackNotice.Text = App.Word(key);
        PlaybackNotice.IsVisible = true;
    }

    internal async Task OpenCitationAsync(Passage passage, Citation citation)
    {
        Locate(passage, citation);
        if (!OperatingSystem.IsWindows() || model?.Current is not { } note ||
            TopLevel.GetTopLevel(this) is not Window owner) return;
        if (!OriginalFile.HasContentId(note.VideoId)) { PlaybackMessage("MissingOriginalId"); return; }
        opening?.Cancel();
        using var attempt = new CancellationTokenSource(TimeSpan.FromMinutes(3));
        opening = attempt;
        try
        {
            string? path = original?.Id == note.VideoId ? original.Value.Path : null;
            if (path == null || !File.Exists(path))
            {
                var files = await owner.StorageProvider.OpenFilePickerAsync(new()
                {
                    Title = App.Word("SelectOriginal"),
                    FileTypeFilter = [new FilePickerFileType(App.Word("SelectOriginal"))
                    { Patterns = OriginalFile.Extensions.Select(ext => "*" + ext).ToArray() }]
                });
                if (files.Count == 0) return;
                using var selected = files[0];
                path = selected.TryGetLocalPath();
            }
            attempt.Token.ThrowIfCancellationRequested();
            if (path == null || !Path.IsPathFullyQualified(path) || path.StartsWith(@"\\", StringComparison.Ordinal))
                throw new IOException();
            if (!OriginalFile.Extensions.Contains(Path.GetExtension(path), StringComparer.OrdinalIgnoreCase))
                throw new IOException();
            // Retain a read-only share through verification and playback to prevent replacement.
            using var lease = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.Read);
            PlaybackMessage("VerifyingOriginal");
            bool matches = await OriginalFile.MatchesAsync(path, note.VideoId, attempt.Token);
            attempt.Token.ThrowIfCancellationRequested();
            if (!matches) { original = null; PlaybackMessage("WrongOriginal"); return; }
            original = (note.VideoId, path);
            PlaybackNotice.IsVisible = false;
            await ShowOriginalAsync(owner, path, citation);
        }
        catch (OperationCanceledException)
        {
            if (ReferenceEquals(opening, attempt) && model?.Evidence == citation) PlaybackMessage("PlaybackFailure");
        }
        catch (Exception e) when (e is IOException or UnauthorizedAccessException or Win32Exception or
            System.Text.Json.JsonException or InvalidOperationException or NotSupportedException)
        { original = null; PlaybackMessage("PlaybackFailure"); }
        finally { if (ReferenceEquals(opening, attempt)) opening = null; }
    }

    [System.Runtime.Versioning.SupportedOSPlatform("windows")]
    private async Task ShowOriginalAsync(Window owner, string path, Citation citation)
    {
        var window = new Window { Title = $"{App.Word("Original")} · {citation.Range}", Width = 800, Height = 500 };
        var player = new OriginalPlayer(path, citation.Start, () =>
        {
            if (window.IsVisible) window.Close();
            PlaybackMessage("PlaybackFailure");
        });
        var bar = new StackPanel { Orientation = Avalonia.Layout.Orientation.Horizontal, Spacing = 8, Margin = new Thickness(8) };
        var play = new Button { Content = App.Word("PlayOriginal") };
        var pause = new Button { Content = App.Word("PauseOriginal") };
        play.Click += (_, _) => player.SetPlaying(true);
        pause.Click += (_, _) => player.SetPlaying(false);
        bar.Children.Add(play);
        bar.Children.Add(pause);
        var clock = new TextBlock { VerticalAlignment = Avalonia.Layout.VerticalAlignment.Center };
        bar.Children.Add(clock);
        var timer = new Avalonia.Threading.DispatcherTimer { Interval = TimeSpan.FromMilliseconds(250) };
        timer.Tick += (_, _) =>
        {
            if (player.CurrentMilliseconds() is { } ms) clock.Text = Citation.Clock(ms);
        };
        var panel = new DockPanel();
        DockPanel.SetDock(bar, Dock.Bottom);
        panel.Children.Add(bar);
        panel.Children.Add(player);
        window.Content = panel;
        timer.Start();
        try { await window.ShowDialog(owner); }
        finally { timer.Stop(); }
    }

    private void CloseCitation(object? sender, RoutedEventArgs e)
    {
        if (model != null) model.Evidence = null;
        Article.Focus();
    }
}
