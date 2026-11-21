// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package modelspaces.capella.puppet;

import org.eclipse.core.runtime.IStatus;
import org.eclipse.equinox.app.IApplication;
import org.eclipse.equinox.app.IApplicationContext;
import org.eclipse.swt.widgets.Display;
import org.eclipse.swt.widgets.Synchronizer;
import org.eclipse.ui.PlatformUI;
import org.eclipse.ui.statushandlers.AbstractStatusHandler;
import org.eclipse.ui.statushandlers.StatusAdapter;
import org.polarsys.capella.core.platform.sirius.ui.app.CapellaWorkbenchAdvisor;

/**
 * Boots Capella without a human in front of it and exposes it over HTTP.
 *
 * Modes (system property {@code puppet.mode}):
 * <ul>
 * <li>{@code workbench} (default): full Capella workbench with a real (invisible, Xvfb) window. Lowest risk: every
 * code path that expects a running workbench finds one.</li>
 * <li>{@code nowindow}: workbench boots without opening a window (it shuts down right away, like Capella's own
 * export command line), then the puppet pumps its own SWT event loop. Cheaper, but some UI code may break.</li>
 * </ul>
 */
public class PuppetApplication implements IApplication {

  static volatile boolean running = true;
  static String mode;

  @Override
  public Object start(IApplicationContext context) throws Exception {
    mode = setting("puppet.mode", "PUPPET_MODE", "workbench");
    int port = Integer.parseInt(setting("puppet.port", "PUPPET_PORT", "8642"));
    long t0 = System.currentTimeMillis();
    log("starting, mode=" + mode + " port=" + port);

    Display display = PlatformUI.createDisplay();
    try {
      if ("nowindow".equals(mode)) {
        PlatformUI.createAndRunWorkbench(display, new Advisor(false, port, t0));
        // The workbench returned (no windows => closed). Keep the display alive and serve.
        // The closed workbench leaves its UISynchronizer on the display, which silently parks every syncExec.
        display.setSynchronizer(new Synchronizer(display));
        PuppetServer.start(port, t0);
        while (running && !display.isDisposed()) {
          if (!display.readAndDispatch()) {
            display.sleep();
          }
        }
      } else {
        PlatformUI.createAndRunWorkbench(display, new Advisor(true, port, t0));
      }
    } finally {
      PuppetServer.stop();
      if (!display.isDisposed()) {
        display.dispose();
      }
    }
    log("stopped");
    return IApplication.EXIT_OK;
  }

  @Override
  public void stop() {
    requestShutdown();
  }

  static void requestShutdown() {
    running = false;
    Display d = Display.getDefault();
    d.asyncExec(() -> {
      if (PlatformUI.isWorkbenchRunning()) {
        PlatformUI.getWorkbench().close();
      }
    });
    d.wake();
  }

  static String setting(String prop, String env, String dflt) {
    String v = System.getProperty(prop);
    if (v == null || v.isEmpty()) {
      v = System.getenv(env);
    }
    return v == null || v.isEmpty() ? dflt : v;
  }

  static void log(String msg) {
    System.out.println("[puppet] " + msg);
    System.out.flush();
  }

  /** Capella's own advisor, minus everything that could block on a human. */
  static class Advisor extends CapellaWorkbenchAdvisor {
    private final boolean windows;
    private final int port;
    private final long t0;

    Advisor(boolean windows, int port, long t0) {
      this.windows = windows;
      this.port = port;
      this.t0 = t0;
    }

    @Override
    public boolean openWindows() {
      return windows ? super.openWindows() : false;
    }

    @Override
    public void postStartup() {
      super.postStartup();
      if (windows) {
        try {
          PuppetServer.start(port, t0);
        } catch (Exception e) {
          log("server failed: " + e);
          e.printStackTrace();
          PlatformUI.getWorkbench().close();
        }
      }
    }

    @Override
    public boolean preShutdown() {
      return true; // never ask "save resources?" etc.
    }

    /** Never open an error dialog: a modal dialog on an invisible screen hangs the UI thread forever. */
    @Override
    public synchronized AbstractStatusHandler getWorkbenchErrorHandler() {
      return new AbstractStatusHandler() {
        @Override
        public void handle(StatusAdapter statusAdapter, int style) {
          IStatus s = statusAdapter.getStatus();
          log("workbench status " + s.getSeverity() + ": " + s.getMessage());
          if (s.getException() != null) {
            s.getException().printStackTrace();
          }
        }
      };
    }
  }
}
