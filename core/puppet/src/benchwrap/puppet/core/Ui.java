// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package benchwrap.puppet.core;

import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.concurrent.Callable;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;
import java.util.concurrent.atomic.AtomicLong;

import org.eclipse.swt.SWT;
import org.eclipse.swt.widgets.Button;
import org.eclipse.swt.widgets.Composite;
import org.eclipse.swt.widgets.Control;
import org.eclipse.swt.widgets.Display;
import org.eclipse.swt.widgets.Label;
import org.eclipse.swt.widgets.Shell;
import org.eclipse.swt.widgets.Text;
import org.eclipse.ui.IWorkbenchWindow;
import org.eclipse.ui.PlatformUI;

/**
 * Everything that touches the modelling tool (EMF/GMF/SWT) runs on the single UI thread. This is the one choke point, so it also:
 * <ul>
 * <li>measures queue vs. work time,</li>
 * <li>records "interaction events" (dialogs, UI callback questions) raised during the call,</li>
 * <li>runs a dialog watchdog: modal shells that pop up while a call is in flight are captured and closed (= cancel),
 * so a dialog on the invisible screen can never hang the puppet,</li>
 * <li>times out with the UI thread's stack if the call is stuck for another reason.</li>
 * </ul>
 * The tool plugs in around each request ({@link Tool#beginRequest}, {@link Tool#endRequest}) and may handle known
 * dialogs itself ({@link Tool#handleDialog}).
 */
public final class Ui {

  public static final AtomicLong calls = new AtomicLong();
  public static final AtomicLong queueNanos = new AtomicLong();
  public static final AtomicLong workNanos = new AtomicLong();
  public static final AtomicLong dialogsClosed = new AtomicLong();

  /** Per-call timing of the last call on this HTTP worker thread. */
  public static final ThreadLocal<long[]> last = ThreadLocal.withInitial(() -> new long[2]);

  /** Interaction events of the call currently running on the UI thread (UI work is serialized, so one is enough). */
  private static final List<Map<String, Object>> events = new ArrayList<>();

  /** Who asked: {route, user, client}, set by the HTTP thread; carried onto the UI thread for the change feed. */
  public static final ThreadLocal<String[]> TAG = new ThreadLocal<>();
  /** The tag of the request whose work is running on the UI thread right now (UI work is serialized). */
  public static volatile String[] currentTag;

  public static final long DEFAULT_TIMEOUT_MS = Long.getLong("puppet.callTimeoutMs", 60_000);

  private Ui() {
  }

  public static synchronized void event(Map<String, Object> e) {
    synchronized (events) {
      events.add(e);
    }
    Log.log("interaction: " + Json.write(e));
  }

  public static List<Map<String, Object>> drainEvents() {
    synchronized (events) {
      List<Map<String, Object>> copy = new ArrayList<>(events);
      events.clear();
      return copy;
    }
  }

  /** a request is running on the UI thread (only touched there) */
  private static boolean inRequest;

  public static <T> T call(Callable<T> work) throws Exception {
    return call(work, DEFAULT_TIMEOUT_MS);
  }

  public static <T> T call(Callable<T> work, long timeoutMs) throws Exception {
    Display display = Display.getDefault();
    if (display.getThread() == Thread.currentThread()) {
      return work.call();
    }
    CompletableFuture<T> future = new CompletableFuture<>();
    long enqueued = System.nanoTime();
    long[] started = new long[1];
    String[] tag = TAG.get();
    // One request at a time, start to finish. A request that pumps the event loop (letting the tool's async work
    // finish) or sits in a modal dialog's nested loop would otherwise run the next queued request inside itself:
    // mixed selections, mixed change-feed attribution. Such a request steps back and retries shortly (FIFO otherwise).
    Runnable[] self = new Runnable[1];
    self[0] = () -> {
      if (inRequest) {
        display.timerExec(15, self[0]);
        return;
      }
      inRequest = true;
      started[0] = System.nanoTime();
      currentTag = tag;
      Tool tool = Server.tool();
      if (tool != null) {
        tool.beginRequest();
      }
      String what = tag == null || tag[0] == null ? "a UI call" : tag[0];
      SystemColors.repair("background work before " + what); // e.g. an idle editor closing between requests
      try {
        future.complete(work.call());
      } catch (Throwable t) {
        future.completeExceptionally(t);
      } finally {
        SystemColors.repair(what);
        if (tool != null) {
          tool.endRequest(tag);
        }
        ChangeFeed.flush(); // one request = one change-feed entry
        currentTag = null;
        inRequest = false;
      }
    };
    display.asyncExec(self[0]);
    long deadline = System.currentTimeMillis() + timeoutMs;
    try {
      while (true) {
        try {
          T result = future.get(250, TimeUnit.MILLISECONDS);
          return result;
        } catch (TimeoutException tick) {
          if (started[0] != 0) {
            display.asyncExec(Ui::sweepDialogs); // runs even inside a nested modal event loop
          }
          if (System.currentTimeMillis() > deadline) {
            throw new UiTimeoutException(timeoutMs, display.getThread());
          }
        }
      }
    } catch (ExecutionException e) {
      Throwable c = e.getCause();
      if (c instanceof Exception) {
        throw (Exception) c;
      }
      throw new RuntimeException(c);
    } finally {
      long done = System.nanoTime();
      long q = (started[0] == 0 ? done : started[0]) - enqueued;
      long w = started[0] == 0 ? 0 : done - started[0];
      calls.incrementAndGet();
      queueNanos.addAndGet(q);
      workNanos.addAndGet(w);
      last.get()[0] = q;
      last.get()[1] = w;
    }
  }

  /** Close every visible modal shell that is not a workbench window, recording what it said. UI thread only. */
  public static void sweepDialogs() {
    Display display = Display.getCurrent();
    if (display == null) {
      return;
    }
    for (Shell shell : display.getShells()) {
      if (shell.isDisposed() || !shell.isVisible() || isWorkbenchWindow(shell)) {
        continue;
      }
      int modal = SWT.APPLICATION_MODAL | SWT.PRIMARY_MODAL | SWT.SYSTEM_MODAL;
      if ((shell.getStyle() & modal) == 0) {
        continue;
      }
      Tool tool = Server.tool();
      if (tool != null && tool.handleDialog(shell)) {
        dialogsClosed.incrementAndGet();
        continue;
      }
      List<String> texts = new ArrayList<>();
      collectTexts(shell, texts);
      event(Json.obj("type", "dialog", "title", shell.getText(), "texts", texts, "action", "closed (cancel)"));
      dialogsClosed.incrementAndGet();
      shell.close();
    }
  }

  private static boolean isWorkbenchWindow(Shell shell) {
    if (!PlatformUI.isWorkbenchRunning()) {
      return false;
    }
    for (IWorkbenchWindow w : PlatformUI.getWorkbench().getWorkbenchWindows()) {
      if (w.getShell() == shell) {
        return true;
      }
    }
    return false;
  }

  private static void collectTexts(Control c, List<String> out) {
    String t = null;
    if (c instanceof Label) {
      t = ((Label) c).getText();
    } else if (c instanceof Text) {
      t = ((Text) c).getText();
    } else if (c instanceof Button) {
      t = "[" + ((Button) c).getText() + "]";
    }
    if (t != null && !t.isBlank()) {
      out.add(t);
    }
    if (c instanceof Composite) {
      for (Control child : ((Composite) c).getChildren()) {
        collectTexts(child, out);
      }
    }
  }

  public static final class UiTimeoutException extends Exception {
    private static final long serialVersionUID = 1L;

    UiTimeoutException(long ms, Thread uiThread) {
      super("UI thread did not finish within " + ms + " ms; UI thread stack:\n" + stack(uiThread));
    }

    private static String stack(Thread t) {
      StringBuilder sb = new StringBuilder();
      for (StackTraceElement e : t.getStackTrace()) {
        sb.append("  at ").append(e).append('\n');
      }
      return sb.toString();
    }
  }
}
