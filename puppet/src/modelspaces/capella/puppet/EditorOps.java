// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package modelspaces.capella.puppet;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

import org.eclipse.core.runtime.NullProgressMonitor;
import org.eclipse.emf.common.notify.Notification;
import org.eclipse.emf.ecore.EObject;
import org.eclipse.emf.ecore.EStructuralFeature;
import org.eclipse.emf.transaction.ResourceSetChangeEvent;
import org.eclipse.emf.transaction.ResourceSetListenerImpl;
import org.eclipse.emf.transaction.TransactionalEditingDomain;
import org.eclipse.sirius.business.api.session.Session;
import org.eclipse.sirius.diagram.DDiagram;
import org.eclipse.sirius.ui.business.api.dialect.DialectUIManager;
import org.eclipse.swt.widgets.Display;
import org.eclipse.ui.IEditorPart;

import benchwrap.puppet.core.Json;
import benchwrap.puppet.core.Ui;

/**
 * The "desktop check" for spike 3: open the real Sirius diagram editor (in the hidden workbench window), let it do
 * whatever it does on opening (refresh, canonical sync, arrange of pending views, figure-driven fix-ups), and record
 * every model change it makes. Zero changes = desktop Capella would show the stored layout as-is and a save without
 * touching anything would be a no-op.
 */
final class EditorOps {

  private EditorOps() {
  }

  static Object openEditor(String aird, String rep, long settleMs, boolean keepOpen) {
    Session s = ModelService.session(aird);
    DDiagram d = DiagramOps.diagram(s, rep);
    TransactionalEditingDomain domain = s.getTransactionalEditingDomain();
    List<Object> changes = new ArrayList<>();
    Map<String, Integer> byFeature = new LinkedHashMap<>();
    ResourceSetListenerImpl spy = new ResourceSetListenerImpl() {
      @Override
      public boolean isPostcommitOnly() {
        return true;
      }

      @Override
      public void resourceSetChanged(ResourceSetChangeEvent event) {
        String label = event.getTransaction() == null || event.getTransaction().getOptions() == null ? null
            : String.valueOf(event.getTransaction().getOptions().get("label"));
        for (Notification n : event.getNotifications()) {
          if (n.isTouch() || !(n.getNotifier() instanceof EObject)) {
            continue;
          }
          EObject o = (EObject) n.getNotifier();
          String f = n.getFeature() instanceof EStructuralFeature ? ((EStructuralFeature) n.getFeature()).getName() : "?";
          String key = o.eClass().getName() + "." + f;
          byFeature.merge(key, 1, Integer::sum);
          if (changes.size() < 40) {
            changes.add(Json.obj("on", key, "old", String.valueOf(n.getOldValue()), "new", String.valueOf(n.getNewValue()),
                "tx", label));
          }
        }
      }
    };
    String statusBefore = s.getStatus().toString();
    domain.addResourceSetListener(spy);
    long t0 = System.nanoTime();
    IEditorPart editor;
    try {
      editor = DialectUIManager.INSTANCE.openEditor(s, d, new NullProgressMonitor());
      pump(settleMs);
    } finally {
      domain.removeResourceSetListener(spy);
    }
    long openMs = (System.nanoTime() - t0) / 1_000_000;
    boolean editorDirty = editor != null && editor.isDirty();
    String statusAfter = s.getStatus().toString();
    if (editor != null && !keepOpen) {
      DialectUIManager.INSTANCE.closeEditor(editor, false);
      pump(200);
    }
    return Json.obj("editor", editor == null ? null : editor.getClass().getSimpleName(), "openMs", openMs,
        "sessionBefore", statusBefore, "sessionAfter", statusAfter, "editorDirty", editorDirty,
        "changeCount", byFeature.values().stream().mapToInt(Integer::intValue).sum(), "byFeature", byFeature,
        "changes", changes, "interactions", Ui.drainEvents());
  }

  /** Run the UI event loop for a while (we are on the UI thread inside an asyncExec), so async work queued by the
   * editor (arrange-on-open, refresh jobs posted with asyncExec) actually executes before we look. */
  private static void pump(long ms) {
    Display display = Display.getCurrent();
    long end = System.currentTimeMillis() + ms;
    while (System.currentTimeMillis() < end) {
      if (!display.readAndDispatch()) {
        try {
          Thread.sleep(10);
        } catch (InterruptedException e) {
          Thread.currentThread().interrupt();
          return;
        }
      }
    }
  }
}
