using Avalonia.Controls;
using Avalonia.Headless.XUnit;
using Avalonia.Interactivity;
using VideoSift.Desktop.Data;
using Xunit;
using Page = VideoSift.Desktop.ViewModels.Page;

namespace VideoSift.Desktop.Tests;

public sealed class IntegratedCoreTests
{
    public static bool Configured => Environment.GetEnvironmentVariable("VIDEOSIFT_TEST_PIPELINE") != null;

    [AvaloniaFact(Skip = "Requires the isolated Rust service started by the integration driver", SkipUnless = nameof(Configured))]
    public async Task TasksControlTheRealCoreAtDurableBoundaries()
    {
        using var deadline = CancellationTokenSource.CreateLinkedTokenSource(TestContext.Current.CancellationToken);
        deadline.CancelAfter(TimeSpan.FromSeconds(50));
        var token = deadline.Token;
        string gate = Environment.GetEnvironmentVariable("VIDEOSIFT_TEST_PIPELINE")!;
        var window = new MainWindow();
        window.Show();
        try
        {
            window.Model.Page = Page.Tasks;
            await ExerciseAsync(window, gate, token);
            var directory = Environment.GetEnvironmentVariable("VIDEOSIFT_TEST_NOTES")!;
            foreach (var name in new[] { "fast-captions", "fast-audio", "standard-captions", "deep-captions" })
            {
                using var file = File.OpenRead(Path.Combine(directory, name + ".json"));
                var note = await StudyNote.ReadAsync(file, token);
                window.Model.Add(note);
                Assert.Same(note, window.Model.Current);
                await NoteExport.WriteAsync(Path.Combine(directory, name + ".txt"), NoteExport.Render(note, App.Word), token);
            }
        }
        finally { window.Close(); }
    }

    private static async Task ExerciseAsync(MainWindow window, string gate, CancellationToken token)
    {
        var model = window.Model;
        window.FindControl<TextBox>("TaskInput")!.Text = "1";

        async Task Click(string name)
        {
            var button = window.FindControl<Button>(name)!;
            Assert.True(button.IsVisible && button.IsEnabled);
            button.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
            while (model.Busy) await Task.Delay(10, token);
        }

        async Task WaitFor(string state, string? stage = null)
        {
            while (true)
            {
                await Click("RefreshTask");
                Assert.Null(model.Diagnostic);
                if (model.SelectedTask is { } task && task.Id == model.TaskId && task.State == state && (stage == null || task.Stage == stage))
                    return;
                token.ThrowIfCancellationRequested();
                await Task.Delay(30, token);
            }
        }

        await WaitFor("running", "ocr");
        Assert.True(model.CanRequest("task.pause"));
        await Click("PauseTask");
        Assert.Equal("pause_requested", model.SelectedTask!.State);
        File.WriteAllText(gate, "release");
        await WaitFor("paused");
        Assert.True(model.CanRequest("task.resume"));
        await Click("ResumeTask");
        Assert.Equal("queued", model.SelectedTask.State);
        await WaitFor("succeeded");
        Assert.Equal(2, model.SelectedTask.Attempt);

        File.Delete(gate);
        window.FindControl<TextBox>("TaskInput")!.Text = "2";
        await WaitFor("paused");
        await Click("ResumeTask");
        await WaitFor("running", "ocr");
        await Click("CancelTask");
        Assert.Equal("running", model.SelectedTask!.State);
        await Click("ConfirmCancelTask");
        Assert.Equal("cancel_requested", model.SelectedTask!.State);
        await WaitFor("cancelled");
        Assert.False(model.CanRequest("task.resume"));
        Assert.Null(model.Diagnostic);
    }
}
