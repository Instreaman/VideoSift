using VideoSift.Desktop.ViewModels;
using Xunit;

namespace VideoSift.Desktop.Tests;

public sealed class IntegratedCoreTests
{
    public static bool Configured => Environment.GetEnvironmentVariable("VIDEOSIFT_TEST_PIPELINE") != null;

    [Fact(Skip = "Requires the isolated Rust service started by the integration driver", SkipUnless = nameof(Configured))]
    public async Task TasksControlTheRealCoreAtDurableBoundaries()
    {
        using var deadline = CancellationTokenSource.CreateLinkedTokenSource(TestContext.Current.CancellationToken);
        deadline.CancelAfter(TimeSpan.FromSeconds(50));
        var token = deadline.Token;
        string gate = Environment.GetEnvironmentVariable("VIDEOSIFT_TEST_PIPELINE")!;
        var model = new Workspace { TaskId = "1" };

        async Task WaitFor(string state, string? stage = null)
        {
            while (true)
            {
                await model.RequestAsync("task.get", token);
                if (model.SelectedTask is { } task && task.Id == model.TaskId && task.State == state && (stage == null || task.Stage == stage))
                    return;
                token.ThrowIfCancellationRequested();
                await Task.Delay(30, token);
            }
        }

        await WaitFor("running", "ocr");
        Assert.True(model.CanRequest("task.pause"));
        await model.RequestAsync("task.pause", token);
        Assert.Equal("pause_requested", model.SelectedTask!.State);
        File.WriteAllText(gate, "release");
        await WaitFor("paused");
        Assert.True(model.CanRequest("task.resume"));
        await model.RequestAsync("task.resume", token);
        Assert.Equal("queued", model.SelectedTask.State);
        await WaitFor("succeeded");
        Assert.Equal(2, model.SelectedTask.Attempt);

        File.Delete(gate);
        model.TaskId = "2";
        await WaitFor("paused");
        await model.RequestAsync("task.resume", token);
        await WaitFor("running", "ocr");
        await model.RequestAsync("task.cancel", token);
        Assert.Equal("cancel_requested", model.SelectedTask!.State);
        await WaitFor("cancelled");
        Assert.False(model.CanRequest("task.resume"));
        Assert.Null(model.Diagnostic);
    }
}
