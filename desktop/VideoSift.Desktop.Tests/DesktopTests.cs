using Avalonia;
using Avalonia.Automation;
using Avalonia.Controls;
using Avalonia.Headless;
using Avalonia.Headless.XUnit;
using Avalonia.Input;
using Avalonia.Media;
using Avalonia.Platform;
using Avalonia.Styling;
using Avalonia.Threading;
using Avalonia.VisualTree;
using VideoSift.Desktop.Data;
using VideoSift.Desktop.ViewModels;
using VideoSift.Desktop.Views;
using Xunit;
using Page = VideoSift.Desktop.ViewModels.Page;

[assembly: AvaloniaTestApplication(typeof(VideoSift.Desktop.Tests.HeadlessApp))]

namespace VideoSift.Desktop.Tests;

public static class HeadlessApp
{
    public static AppBuilder BuildAvaloniaApp() => AppBuilder.Configure<App>().UseSkia().UseHeadless(new() { UseHeadlessDrawing = false });
}

public sealed class DesktopTests
{
    [AvaloniaFact]
    public void AppearanceAndLocalizedNamesFollowTheSettingsControls()
    {
        var window = new MainWindow();
        window.Show();
        try
        {
            window.Model.Page = Page.Settings;
            window.FindControl<ComboBox>("LanguagePicker")!.SelectedIndex = 1;
            Assert.Equal("Settings", window.FindControl<TextBlock>("PageHeading")!.Text);
            Assert.Equal("Library", AutomationProperties.GetName(window.FindControl<Button>("NavLibrary")!));
            window.FindControl<CheckBox>("LargeControls")!.IsChecked = true;
            Assert.Equal(40, window.FindControl<Button>("NavLibrary")!.MinHeight);
            var themes = window.FindControl<ComboBox>("ThemePicker")!;
            foreach (int index in new[] { 1, 2 })
            {
                themes.SelectedIndex = index;
                Dispatcher.UIThread.RunJobs();
                Assert.Equal(index == 1 ? ThemeVariant.Light : ThemeVariant.Dark, window.ActualThemeVariant);
                double Lum(string key)
                {
                    Assert.True(window.TryFindResource("Brush." + key, window.ActualThemeVariant, out var brush));
                    var c = Assert.IsAssignableFrom<ISolidColorBrush>(brush).Color;
                    static double Linear(byte n) => n / 255d <= 0.04045 ? n / 255d / 12.92 : Math.Pow((n / 255d + 0.055) / 1.055, 2.4);
                    return Linear(c.R) * .2126 + Linear(c.G) * .7152 + Linear(c.B) * .0722;
                }
                foreach (var (a, b, minimum) in new[] { ("Text","Surface",4.5), ("Secondary","Bg",4.5),
                    ("Accent","OnAccent",4.5), ("Border","Surface",3d), ("Accent","Bg",3d) })
                {
                    double x = Lum(a), y = Lum(b);
                    Assert.True((Math.Max(x, y) + .05) / (Math.Min(x, y) + .05) >= minimum);
                }
            }
            SystemContrast.Apply(new PlatformColorValues { ContrastPreference = ColorContrastPreference.High });
            Assert.True(Application.Current!.Resources.ContainsKey("Brush.Accent"));
        }
        finally
        {
            SystemContrast.Apply(new PlatformColorValues());
            window.FindControl<CheckBox>("LargeControls")!.IsChecked = false;
            window.FindControl<ComboBox>("LanguagePicker")!.SelectedIndex = 0;
            window.FindControl<ComboBox>("ThemePicker")!.SelectedIndex = 0;
            window.Close();
        }
    }

    [AvaloniaTheory]
    [InlineData(1d, 1120)]
    [InlineData(1.5d, 840)]
    [InlineData(2d, 460)]
    public void NativePagesKeyboardAndBothLayoutsPreserveSelectedEvidence(double scale, int width)
    {
        var window = new MainWindow { Width = width };
        window.Show();
        try
        {
            window.SetRenderScaling(scale);
            window.Width = width;
            foreach (Page page in Enum.GetValues<Page>())
            {
                window.Model.Page = page;
                Dispatcher.UIThread.RunJobs();
                Assert.True(window.FindControl<Control>(page + "Page")!.IsVisible);
            }
            var note = StudyNote.Parse(StudyNoteTests.Fixture("cited_formula_note"));
            window.Model.Add(note);
            window.Model.Query = "x+y";
            var library = window.FindControl<LibraryView>("LibraryPage")!;
            var mode = library.FindControl<ComboBox>("Mode")!;
            var passage = note.Passages[0];
            library.Locate(passage, passage.Citations[0]);
            foreach (var selection in new[] { 1, 0 })
            {
                mode.SelectedIndex = selection;
                Dispatcher.UIThread.RunJobs();
                Assert.Equal((ReaderLayout)selection, window.Model.Layout);
                Assert.Same(note, window.Model.Current);
                Assert.Same(passage, window.Model.Passage);
                Assert.Same(passage.Citations[0], window.Model.Evidence);
                Assert.Equal("x+y", window.Model.Query);
            }
            Assert.True(mode.Focus());
            window.KeyPressQwerty(PhysicalKey.Tab, RawInputModifiers.None);
            window.KeyReleaseQwerty(PhysicalKey.Tab, RawInputModifiers.None);
            Assert.False(mode.IsFocused);
            Assert.NotEmpty(AutomationProperties.GetName(mode)!);
            Assert.True(library.Bounds.Width > 0);
            Assert.True(window.FindControl<TextBlock>("PageHeading")!.IsVisible);
        }
        finally { window.Close(); }
    }

    [AvaloniaFact]
    public void LongArticleVirtualizesAndMarkdownNeverCreatesAnExternalNavigator()
    {
        var window = new MainWindow();
        window.Show();
        try
        {
            var note = StudyNote.Parse(StudyNoteTests.Fixture("cited_formula_note"));
            var items = Enumerable.Range(1, 600).Select(i => note.Passages[0] with
            { Id = i.ToString(), Body = $"## Section {i}\n**Evidence** [external](https://invalid.example) <script>example</script>" }).ToArray();
            window.Model.Add(note with { Passages = items });
            Dispatcher.UIThread.RunJobs();
            var article = window.FindControl<LibraryView>("LibraryPage")!.FindControl<ListBox>("Article")!;
            Assert.InRange(article.GetRealizedContainers().Count(), 1, 100);
            article.ScrollIntoView(items[^1]);
            Dispatcher.UIThread.RunJobs();
            Assert.NotNull(article.ContainerFromIndex(599));
            Assert.Empty(article.GetVisualDescendants().OfType<HyperlinkButton>());
            Assert.NotEmpty(article.GetVisualDescendants().OfType<MarkdownView>());
        }
        finally { window.Close(); }
    }
}
