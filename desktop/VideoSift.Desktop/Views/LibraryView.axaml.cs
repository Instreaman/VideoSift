using System.ComponentModel;
using Avalonia;
using Avalonia.Controls;
using Avalonia.Interactivity;
using Avalonia.VisualTree;
using VideoSift.Desktop.Data;
using VideoSift.Desktop.ViewModels;

namespace VideoSift.Desktop.Views;

public partial class LibraryView : UserControl
{
    private Workspace? model;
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
    private void CloseCitation(object? sender, RoutedEventArgs e)
    {
        if (model != null) model.Evidence = null;
        Article.Focus();
    }
}
