// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package benchwrap.papyrus.puppet;

import org.eclipse.core.resources.ResourcesPlugin;
import org.eclipse.core.runtime.IAdaptable;
import org.eclipse.core.runtime.IStatus;
import org.eclipse.equinox.app.IApplication;
import org.eclipse.equinox.app.IApplicationContext;
import org.eclipse.swt.widgets.Display;
import org.eclipse.ui.PlatformUI;
import org.eclipse.ui.application.IWorkbenchConfigurer;
import org.eclipse.ui.application.IWorkbenchWindowConfigurer;
import org.eclipse.ui.application.WorkbenchAdvisor;
import org.eclipse.ui.application.WorkbenchWindowAdvisor;
import org.eclipse.ui.ide.IDE;
import org.eclipse.ui.statushandlers.AbstractStatusHandler;
import org.eclipse.ui.statushandlers.StatusAdapter;

/**
 * Boots Eclipse Papyrus without a human in front of it and exposes it over HTTP.
 *
 * A full workbench with a real (invisible, Xvfb) window: Papyrus' editor, page manager and the UI services some
 * edit parts look up expect one. Unlike the Capella puppet there is no product advisor to reuse (Papyrus runs the
 * stock {@code org.eclipse.ui.ide.workbench} application, whose advisor is internal), so this is a plain public
 * {@link WorkbenchAdvisor} that opens no intro and asks nothing.
 */
public class PuppetApplication implements IApplication {

  static volatile boolean running = true;
  static final String PERSPECTIVE = "org.eclipse.papyrus.infra.core.perspective";

  @Override
  public Object start(IApplicationContext context) throws Exception {
    int port = Integer.parseInt(setting("puppet.port", "PUPPET_PORT", "8642"));
    long t0 = System.currentTimeMillis();
    log("starting, port=" + port);
    Display display = PlatformUI.createDisplay();
    try {
      PlatformUI.createAndRunWorkbench(display, new Advisor(port, t0));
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

  static class Advisor extends WorkbenchAdvisor {
    private final int port;
    private final long t0;

    Advisor(int port, long t0) {
      this.port = port;
      this.t0 = t0;
    }

    @Override
    public void initialize(IWorkbenchConfigurer configurer) {
      super.initialize(configurer);
      configurer.setSaveAndRestore(false);
      IDE.registerAdapters(); // workspace resources adapt to workbench adapters (navigator, properties)
    }

    @Override
    public String getInitialWindowPerspectiveId() {
      return PERSPECTIVE;
    }

    @Override
    public IAdaptable getDefaultPageInput() {
      return ResourcesPlugin.getWorkspace().getRoot();
    }

    @Override
    public WorkbenchWindowAdvisor createWorkbenchWindowAdvisor(IWorkbenchWindowConfigurer configurer) {
      return new WorkbenchWindowAdvisor(configurer) {
        @Override
        public void openIntro() {
          // never: the welcome page is a browser widget on an invisible screen
        }
      };
    }

    @Override
    public void postStartup() {
      super.postStartup();
      try {
        PuppetServer.start(port, t0);
      } catch (Exception e) {
        log("server failed: " + e);
        e.printStackTrace();
        PlatformUI.getWorkbench().close();
      }
    }

    @Override
    public boolean preShutdown() {
      return true; // never ask "save resources?" etc.
    }

    @Override
    public void postShutdown() {
      try {
        ResourcesPlugin.getWorkspace().save(true, null);
      } catch (Exception e) {
        log("workspace save failed: " + e);
      }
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
