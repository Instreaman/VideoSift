using System.ComponentModel;
using System.Text.Json;
using Avalonia;
using Avalonia.Controls;
using Avalonia.Interactivity;
using Avalonia.Platform;
using Avalonia.Platform.Storage;
using Avalonia.Styling;
using Avalonia.VisualTree;
using VideoSift.Desktop.Data;
using VideoSift.Desktop.ViewModels;
using VideoSift.Desktop.Views;
using Page = VideoSift.Desktop.ViewModels.Page;

namespace VideoSift.Desktop;

public partial class MainWindow : Window
{
    public Workspace Model { get; } = new();
    private readonly CancellationTokenSource lifetime = new();
    private string? confirming;
    private string? notice;
    private bool ready, translating;

    public MainWindow()
    {
        InitializeComponent();
        DataContext = Model;
        ThemePicker.SelectedIndex = 0;
        LanguagePicker.SelectedIndex = 0;
        Model.PropertyChanged += ModelChanged;
        ready = true;
        Translate();
        RefreshPage();
        SizeChanged += (_, _) => ArrangeShell();
        Opened += (_, _) =>
        {
            ArrangeShell();
            if (Application.Current!.PlatformSettings != null)
            {
                Application.Current!.PlatformSettings.ColorValuesChanged += OnSystemColors;
                SystemContrast.Apply(Application.Current!.PlatformSettings.GetColorValues());
            }
        };
        Closed += (_, _) =>
        {
            if (Application.Current!.PlatformSettings != null) Application.Current!.PlatformSettings.ColorValuesChanged -= OnSystemColors;
            Model.PropertyChanged -= ModelChanged;
            lifetime.Cancel();
            lifetime.Dispose();
        };
    }

    private static void OnSystemColors(object? sender, PlatformColorValues colors) => SystemContrast.Apply(colors);

    private void Translate()
    {
        translating = true;
        CompactNav.ItemsSource = Enum.GetNames<Page>().Select(App.Word).ToArray();
        CompactNav.SelectedIndex = (int)Model.Page;
        translating = false;
        LibraryPage.Translate();
        foreach (var state in TaskList.GetVisualDescendants().OfType<TaskStateLabel>()) state.Refresh();
        RefreshPage();
    }

    private void ArrangeShell()
    {
        bool narrow = ClientSize.Width < 780;
        NavButtons.IsVisible = !narrow;
        CompactNav.IsVisible = narrow;
        Shell.ColumnDefinitions = new(narrow ? "*" : "160,*");
        Shell.RowDefinitions = new(narrow ? "Auto,Auto,*" : "Auto,*");
        Grid.SetRowSpan(NavPanel, narrow ? 1 : 2);
        Grid.SetColumn(Header, narrow ? 0 : 1);
        Grid.SetRow(Header, narrow ? 1 : 0);
        Grid.SetColumn(Pages, narrow ? 0 : 1);
        Grid.SetRow(Pages, narrow ? 2 : 1);
    }

    private void ModelChanged(object? sender, PropertyChangedEventArgs e)
    {
        if (e.PropertyName is nameof(Workspace.TaskId) or nameof(Workspace.SelectedTask) or nameof(Workspace.Page))
            confirming = null;
        if (e.PropertyName == nameof(Workspace.Page))
        {
            notice = null;
            if (Model.Page == Page.Performance) Model.Sample();
        }
        if (e.PropertyName is nameof(Workspace.Page) or nameof(Workspace.Recent) or nameof(Workspace.TaskId)
            or nameof(Workspace.SelectedTask) or nameof(Workspace.Diagnostic) or nameof(Workspace.Busy) or nameof(Workspace.Progress))
            RefreshPage();
    }

    private void RefreshPage()
    {
        var page = Model.Page;
        Control[] pages = [OverviewPage, TasksPage, LibraryPage, PerformancePage, SettingsPage];
        Button[] buttons = [NavOverview, NavTasks, NavLibrary, NavPerformance, NavSettings];
        for (int i = 0; i < pages.Length; i++)
        {
            pages[i].IsVisible = i == (int)page;
            buttons[i].Classes.Set("active", i == (int)page);
        }
        CompactNav.SelectedIndex = (int)page;
        PageHeading.Text = App.Word(page.ToString());
        Feedback.Text = notice == null ? "" : App.Word(notice);
        Feedback.IsVisible = notice != null;
        EmptyRecent.IsVisible = Model.Recent.Count == 0;
        TaskMessage.Text = Model.Diagnostic != null ? string.Format(App.Word(Model.Diagnostic), Model.RpcCode)
            : Model.Busy ? App.Word("Busy") : Model.Tasks.Count == 0 ? App.Word("NoTasks") : "";
        TaskInput.IsEnabled = !Model.Busy;
        RefreshTask.IsEnabled = Model.CanRequest("task.get");
        PauseTask.IsEnabled = Model.CanRequest("task.pause");
        ResumeTask.IsEnabled = Model.CanRequest("task.resume");
        CancelTask.IsEnabled = Model.CanRequest("task.cancel");
        ConfirmCancelTask.IsVisible = confirming != null;
        KeepTaskButton.IsVisible = confirming != null;
        CancelTask.IsVisible = confirming == null;
        var t = Model.SelectedTask;
        TaskProgressBar.IsVisible = Model.Busy || Model.Progress != null;
        TaskProgressBar.IsIndeterminate = Model.Busy || Model.Progress?.Total is null or 0;
        TaskProgressBar.Maximum = Math.Max(1, Model.Progress?.Total ?? 1);
        TaskProgressBar.Value = Model.Progress?.Completed ?? 0;
        TaskDetails.Text = t == null ? "" : string.Join("   ", new[]
        {
            App.Word("LastKnown"), t.Id, App.Word(t.State), App.Word(t.Stage),
            $"{App.Word("Attempt")} {t.Attempt}", t.Error == null ? "" : $"{App.Word("CoreError")} {t.Error}",
            Model.Progress is { } p ? $"{App.Word(p.Stage)}  {p.Completed} / {p.Total?.ToString() ?? "?"}" : ""
        }.Where(x => x.Length > 0));
    }

    private void Navigate(object? sender, RoutedEventArgs e)
    {
        if (sender is Button { Tag: string name }) Model.Page = Enum.Parse<Page>(name);
    }
    private void CompactNavigate(object? sender, SelectionChangedEventArgs e)
    {
        if (ready && !translating && CompactNav.SelectedIndex >= 0) Model.Page = (Page)CompactNav.SelectedIndex;
    }
    private void OpenRecent(object? sender, SelectionChangedEventArgs e)
    {
        if (RecentList.SelectedItem is not StudyNote note) return;
        Model.Query = "";
        Model.Current = note;
        Model.Page = Page.Library;
        RecentList.SelectedItem = null;
    }

    private async void OpenNote(object? sender, RoutedEventArgs e) => await PickNoteAsync();
    internal async Task PickNoteAsync()
    {
        try
        {
            var files = await StorageProvider.OpenFilePickerAsync(new()
            {
                Title = App.Word("OpenNote"),
                AllowMultiple = false,
                FileTypeFilter = [new FilePickerFileType(App.Word("FileType")) { Patterns = ["*.json"] }]
            });
            if (files.Count == 0) return;
            using var file = files[0];
            await using var stream = await file.OpenReadAsync();
            var token = lifetime.Token;
            var note = await Task.Run(() => StudyNote.ReadAsync(stream, token), token);
            if (!token.IsCancellationRequested) { notice = null; Model.Add(note); RefreshPage(); }
        }
        catch (OperationCanceledException) { }
        catch (Exception e) when (e is IOException or InvalidDataException or JsonException or UnauthorizedAccessException
            or ArgumentException or NotSupportedException)
        { ShowNotice("Failure"); }
    }

    private async void SelectVideo(object? sender, RoutedEventArgs e)
    {
        try
        {
            var files = await StorageProvider.OpenFilePickerAsync(new()
            {
                Title = App.Word("AddVideo"),
                FileTypeFilter = [new FilePickerFileType(App.Word("VideoFile")) { Patterns = ["*.mp4", "*.mkv", "*.mov", "*.webm"] }]
            });
            if (files.Count > 0) { using var file = files[0]; Model.VideoName = file.Name; }
        }
        catch (Exception x) when (x is IOException or UnauthorizedAccessException or NotSupportedException) { ShowNotice("PickFailure"); }
    }

    internal async Task ExportAsync()
    {
        if (Model.Current is not { } note) return;
        try
        {
            using var handle = await StorageProvider.SaveFilePickerAsync(new()
            {
                Title = App.Word("Export"),
                SuggestedFileName = "VideoSift-notes.txt",
                DefaultExtension = "txt",
                FileTypeChoices = [new FilePickerFileType(App.Word("PlainText")) { Patterns = ["*.txt"] }],
                ShowOverwritePrompt = true
            });
            if (handle == null) return;
            var path = handle.TryGetLocalPath() ?? throw new IOException();
            string body = NoteExport.Render(note, App.Word);
            await NoteExport.WriteAsync(path, body, lifetime.Token);
            ShowNotice("ExportDone");
        }
        catch (OperationCanceledException) { }
        catch (Exception x) when (x is IOException or UnauthorizedAccessException or NotSupportedException) { ShowNotice("ExportFailure"); }
    }

    private void ShowNotice(string key) { notice = key; RefreshPage(); }
    private async void TaskAction(object? sender, RoutedEventArgs e)
    {
        if (sender is not Button { Tag: string method }) return;
        if (method == "task.cancel" && confirming != Model.TaskId) return;
        confirming = null;
        await Model.RequestAsync(method, lifetime.Token);
        RefreshPage();
    }
    private void AskCancel(object? sender, RoutedEventArgs e) { confirming = Model.TaskId; RefreshPage(); ConfirmCancelTask.Focus(); }
    private void KeepTask(object? sender, RoutedEventArgs e) { confirming = null; RefreshPage(); CancelTask.Focus(); }
    private void Sample(object? sender, RoutedEventArgs e) => Model.Sample();
    private void ThemeChanged(object? sender, SelectionChangedEventArgs e)
    {
        if (ready) Application.Current!.RequestedThemeVariant = ThemePicker.SelectedIndex switch
        { 1 => ThemeVariant.Light, 2 => ThemeVariant.Dark, _ => ThemeVariant.Default };
    }
    private void LanguageChanged(object? sender, SelectionChangedEventArgs e)
    {
        if (!ready) return;
        ((App)Application.Current!).SetLanguage(LanguagePicker.SelectedIndex == 1 ? "en-US" : "zh-CN");
        Translate();
    }
    private void SizeSettingChanged(object? sender, RoutedEventArgs e)
    {
        if (!ready) return;
        Application.Current!.Resources["ControlHeight"] = LargeControls.IsChecked == true ? 40d : 32d;
        Application.Current.Resources["BodySize"] = LargeControls.IsChecked == true ? 16d : 14d;
    }
}
