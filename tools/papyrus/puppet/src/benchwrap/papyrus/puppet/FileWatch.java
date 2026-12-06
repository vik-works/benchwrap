// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package benchwrap.papyrus.puppet;

import java.util.ArrayList;
import java.util.List;

import org.eclipse.core.resources.IResource;
import org.eclipse.core.resources.IResourceChangeEvent;
import org.eclipse.core.resources.IResourceChangeListener;
import org.eclipse.core.resources.IResourceDelta;
import org.eclipse.core.resources.ResourcesPlugin;
import org.eclipse.emf.common.util.URI;
import org.eclipse.papyrus.infra.core.services.ServiceException;
import org.eclipse.papyrus.infra.ui.services.ResourceUpdateService;

import benchwrap.puppet.core.Json;
import benchwrap.puppet.core.Ui;

/**
 * A headless session's stand-in for Papyrus' {@link ResourceUpdateService}.
 * <p>
 * That service listens to the workspace and, when a file of the model changes on disk, schedules a job that closes or
 * reloads the model's editor; it knows its own saves only through the editor's save events, which a headless save
 * ({@code ModelSet.save}) does not fire. So every puppet /save looked like an outside change, and the job's set-up
 * asked the editor stand-in ({@link ModelService#registerNoEditor}) for its site: a NullPointerException in the log per
 * saved file. With no editor there is nothing to reload, so the service's workspace listener is removed; this one
 * reports a real outside change (a file of the open model rewritten or deleted by something else than the puppet's
 * save) as an interaction, the dialog Papyrus would have opened, and keeps the model in memory.
 */
final class FileWatch implements IResourceChangeListener {

  /** UI thread: a puppet save is writing the model's files (their deltas are ours). */
  static boolean saving;

  private final ModelService.Session s;

  private FileWatch(ModelService.Session s) {
    this.s = s;
  }

  /** Replace the session's ResourceUpdateService listener by a FileWatch (headless sessions only). */
  static FileWatch install(ModelService.Session s) {
    try {
      s.registry.getService(ResourceUpdateService.class).disposeService(); // public: removes its workspace listener
    } catch (ServiceException e) {
      // not started: nothing listens
    }
    FileWatch w = new FileWatch(s);
    ResourcesPlugin.getWorkspace().addResourceChangeListener(w, IResourceChangeEvent.POST_CHANGE);
    return w;
  }

  void uninstall() {
    ResourcesPlugin.getWorkspace().removeResourceChangeListener(this);
  }

  @Override
  public void resourceChanged(IResourceChangeEvent event) {
    if (saving || event.getDelta() == null) {
      return;
    }
    List<String> changed = new ArrayList<>();
    try {
      event.getDelta().accept(d -> {
        if (d.getResource().getType() != IResource.FILE) {
          return true;
        }
        boolean content = d.getKind() == IResourceDelta.CHANGED
            && (d.getFlags() & (IResourceDelta.CONTENT | IResourceDelta.REPLACED)) != 0;
        if ((content || d.getKind() == IResourceDelta.REMOVED)
            && s.modelSet.getResource(URI.createPlatformResourceURI(d.getFullPath().toString(), true), false) != null) {
          changed.add(d.getFullPath().toString() + (d.getKind() == IResourceDelta.REMOVED ? " (deleted)" : ""));
        }
        return false;
      });
    } catch (org.eclipse.core.runtime.CoreException e) {
      PuppetApplication.log("file watch: " + e);
      return;
    }
    if (!changed.isEmpty()) {
      Ui.event(Json.obj("type", "papyrus-reload", "question",
          "Files of the open model changed on disk: Papyrus would reload its editor", "detail", changed, "model", s.di,
          "answer", "kept the model in memory (reopen it to load the files)"));
    }
  }
}
