// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package modelspaces.capella.puppet;

import java.util.ArrayList;
import java.util.List;
import java.util.Map;

import org.eclipse.core.runtime.NullProgressMonitor;
import org.eclipse.emf.common.command.Command;
import org.eclipse.emf.common.command.CommandStack;
import org.eclipse.emf.ecore.EObject;
import org.eclipse.emf.ecore.EStructuralFeature;
import org.eclipse.emf.ecore.util.EcoreUtil;
import org.eclipse.gef.EditPart;
import org.eclipse.gef.GraphicalViewer;
import org.eclipse.gmf.runtime.diagram.ui.parts.DiagramEditor;
import org.eclipse.gmf.runtime.notation.View;
import org.eclipse.jface.action.IContributionItem;
import org.eclipse.jface.viewers.ISelection;
import org.eclipse.jface.viewers.IStructuredSelection;
import org.eclipse.jface.viewers.StructuredSelection;
import org.eclipse.jface.viewers.TreeViewer;
import org.eclipse.sirius.business.api.session.Session;
import org.eclipse.sirius.diagram.DDiagram;
import org.eclipse.sirius.diagram.DDiagramElement;
import org.eclipse.sirius.diagram.ui.business.api.view.SiriusGMFHelper;
import org.eclipse.sirius.ui.business.api.dialect.DialectUIManager;
import org.eclipse.sirius.viewpoint.DRepresentationDescriptor;
import org.eclipse.sirius.viewpoint.DSemanticDecorator;
import org.eclipse.swt.SWT;
import org.eclipse.swt.dnd.Clipboard;
import org.eclipse.swt.dnd.TextTransfer;
import org.eclipse.swt.widgets.Display;
import org.eclipse.swt.widgets.Event;
import org.eclipse.swt.widgets.Menu;
import org.eclipse.swt.widgets.MenuItem;
import org.eclipse.ui.IEditorPart;
import org.eclipse.ui.IViewPart;
import org.eclipse.ui.IWorkbenchPage;
import org.eclipse.ui.IWorkbenchPart;
import org.eclipse.ui.PlatformUI;
import org.eclipse.ui.navigator.CommonNavigator;
import org.polarsys.capella.common.ef.ExecutionManager;
import org.polarsys.capella.common.helpers.TransactionHelper;
import org.polarsys.capella.core.platform.sirius.ui.commands.CapellaDeleteCommand;

import benchwrap.puppet.core.Json;
import benchwrap.puppet.core.Ui;
import benchwrap.puppet.core.ChangeFeed;

/**
 * Capella's own context menus, read from the real widgets: the element is selected in Capella's Project Explorer, or
 * its view in the real diagram editor (both in the hidden workbench window), the popup menu populates itself as it
 * does before it shows (SWT.Show runs every contribution: Capella's, Sirius', the add-ons'), and we walk the items.
 * Nothing is rebuilt by hand. Running an item is "clicking" that same widget.
 *
 * Each item gets a mode: "run" (fired as is: no dialog), "copy" (fired, then the clipboard text is returned),
 * "delete" / "deleteFromDiagram" / "select" / "newDiagram" (the browser does it with its own flow), "desktop" (opens a
 * dialog or a view: needs a desktop session), "hidden" (Capella's raw Undo/Redo: the app has its own).
 */
final class MenuOps {

  private MenuOps() {
  }

  static final String EXPLORER = "capella.project.explorer";

  /** the one diagram editor kept open for diagram menus; closed when another diagram asks, or after a while idle */
  private static IEditorPart editor;
  private static String editorRep;
  private static long editorUsed;
  private static final long EDITOR_IDLE_MS = 120_000;

  // ---------------------------------------------------------------------------------------------------------- list

  static Object list(String aird, String where, String rep, String target) throws Exception {
    Session s = ModelService.session(aird);
    long t0 = System.nanoTime();
    Menu m = open(s, where, rep, target);
    List<Object> items = m == null ? List.of() : walk(m, new ArrayList<>(), kindOf(s, where, target));
    return Json.obj("ms", (System.nanoTime() - t0) / 1_000_000, "items", items);
  }

  private static List<Object> walk(Menu m, List<String> path, String where) {
    m.notifyListeners(SWT.Show, new Event());
    List<Object> out = new ArrayList<>();
    boolean lastSep = true;
    for (MenuItem it : m.getItems()) {
      if ((it.getStyle() & SWT.SEPARATOR) != 0) {
        if (!lastSep) {
          out.add(Json.obj("sep", true));
        }
        lastSep = true;
        continue;
      }
      String label = label(it);
      if (label.isEmpty()) {
        continue;
      }
      List<String> p = new ArrayList<>(path);
      p.add(label);
      Menu sub = it.getMenu();
      if (sub != null) {
        List<Object> kids = path.size() < 3 ? walk(sub, p, where) : List.of();
        if (kids.isEmpty()) {
          continue;
        }
        boolean any = kids.stream().anyMatch(k -> {
          Object mode = ((Map<?, ?>) k).get("mode");
          return mode != null && !"desktop".equals(mode);
        });
        out.add(Json.obj("label", label, "enabled", it.isEnabled(), "mode", any ? "sub" : "desktop", "icon", icon(it),
            "children", kids));
      } else {
        String mode = mode(p, where);
        if ("hidden".equals(mode)) {
          continue;
        }
        Object data = it.getData();
        out.add(Json.obj("label", label, "enabled", it.isEnabled(), "mode", mode, "icon", icon(it), "checked",
            (it.getStyle() & (SWT.CHECK | SWT.RADIO)) != 0 && it.getSelection() ? true : null, "id",
            data instanceof IContributionItem ? ((IContributionItem) data).getId() : null));
      }
      lastSep = false;
    }
    if (!out.isEmpty() && ((Map<?, ?>) out.get(out.size() - 1)).containsKey("sep")) {
      out.remove(out.size() - 1);
    }
    m.notifyListeners(SWT.Hide, new Event());
    return out;
  }

  /** the item's image, served like the tree's icons (/icon/<key>) */
  private static String icon(MenuItem it) {
    try {
      return Icons.keyTransient(it.getImage());
    } catch (RuntimeException e) {
      return null;
    }
  }

  private static String label(MenuItem it) {
    return it.getText().replaceAll("\t.*$", "").replace("&&", "\u0000").replace("&", "").replace("\u0000", "&").trim();
  }

  /** "tree" for a model element, "rep" for a representation in the tree (its delete is not the element delete) */
  private static String kindOf(Session s, String where, String target) {
    return "tree".equals(where) && element(s, target) == null ? "rep" : where;
  }

  /** what the browser may do with a leaf item (see the class comment) */
  static String mode(List<String> p, String where) {
    String top = p.get(0);
    String all = String.join("/", p);
    if (p.size() == 1 && (top.startsWith("Undo") || top.startsWith("Redo"))) {
      return "hidden";
    }
    if (p.size() == 2 && (top.startsWith("New Diagram") || ("diagram".equals(where) && top.equals("New")))) {
      return "newDiagram";
    }
    if (top.equals("Copy As")) {
      return "copy";
    }
    if (("tree".equals(where) && all.equals("Delete")) || all.equals("Edit/Delete from Model")) {
      return "delete";
    }
    if (all.equals("Edit/Delete from Diagram")) {
      return "deleteFromDiagram";
    }
    if (all.equals("Show in Semantic Browser") || all.equals("Show in Project Explorer")) {
      return "select";
    }
    String leaf = p.get(p.size() - 1);
    if (leaf.endsWith("...") || leaf.endsWith("…")) {
      return "desktop"; // Eclipse's convention: an ellipsis opens a dialog
    }
    for (String ok : RUN) {
      if (ok.endsWith("/") ? all.startsWith(ok) : all.equals(ok)) {
        return "run";
      }
    }
    return "desktop";
  }

  /** items that run without a dialog; everything else is "desktop" until its dialog is relayed to the browser */
  private static final List<String> RUN = List.of("Add Capella Element/", "Move Up", "Move Down", "Sort Content",
      "Sort Selection", "Modeling Accelerators/", "Show Related Element(s) in Project Explorer/", "Capella Select/",
      "Show/Hide/", "Layout/All", "Layout/Selection", "Format/Align/", "Format/Distribute/", "Format/Order/",
      "Format/Font Color/", "Format/Fill Color/", "Format/Line Color/", "Format/Line Width/", "Format/Line Type/",
      "Format/Arrow Type/", "Format/Text Alignment/");

  // ----------------------------------------------------------------------------------------------------------- run

  static Object run(String aird, String where, String rep, String target, List<String> path) throws Exception {
    Session s = ModelService.session(aird);
    String mode = mode(path, kindOf(s, where, target));
    if (!"run".equals(mode) && !"copy".equals(mode)) {
      throw new IllegalStateException("“" + String.join(" ▸ ", path) + "” is not run here (" + mode + ")");
    }
    Menu m = open(s, where, rep, target);
    if (m == null) {
      throw new IllegalStateException("no context menu");
    }
    MenuItem it = find(m, path, 0);
    if (it == null) {
      throw new IllegalArgumentException("not in the menu: " + String.join(" ▸ ", path));
    }
    if (!it.isEnabled()) {
      throw new IllegalStateException("Capella has “" + String.join(" ▸ ", path) + "” disabled here");
    }
    String what = targetName(s, where, rep, target);
    EObject owner = "tree".equals(where) ? element(s, target) : null;
    List<EObject> kids0 = owner == null ? List.of() : new ArrayList<>(owner.eContents());
    CommandStack stack = s.getTransactionalEditingDomain().getCommandStack();
    Command top0 = stack.getUndoCommand();
    if ((it.getStyle() & SWT.CHECK) != 0) {
      it.setSelection(!it.getSelection());
    } else if ((it.getStyle() & SWT.RADIO) != 0) {
      it.setSelection(true);
    }
    it.notifyListeners(SWT.Selection, new Event());
    pump(300);
    boolean changed = ChangeFeed.hasPending() || stack.getUndoCommand() != top0;
    if (changed) {
      DiagramOps.changes++;
      ChangeFeed.annotate("summary", String.join(" ▸ ", path) + " on “" + what + "”");
    }
    List<Object> created = new ArrayList<>();
    if (owner != null && changed) {
      for (EObject k : owner.eContents()) {
        if (!kids0.contains(k) && EcoreUtil.getID(k) != null) {
          created.add(EcoreUtil.getID(k));
        }
      }
    }
    return Json.obj("changed", changed, "created", created, "selection", selectionAfter(where), "text",
        "copy".equals(mode) ? clipboard() : null, "interactions", Ui.drainEvents());
  }

  private static MenuItem find(Menu m, List<String> path, int i) {
    m.notifyListeners(SWT.Show, new Event());
    for (MenuItem it : m.getItems()) {
      if ((it.getStyle() & SWT.SEPARATOR) == 0 && label(it).equals(path.get(i))) {
        if (i == path.size() - 1) {
          return it;
        }
        return it.getMenu() == null ? null : find(it.getMenu(), path, i + 1);
      }
    }
    return null;
  }

  /** Capella's explorer delete without its dialog: the browser asked for confirmation already. */
  static Object deleteElement(String aird, String id) {
    Session s = ModelService.session(aird);
    EObject o = ModelTree.find(s, id);
    if (o == null) {
      throw new IllegalArgumentException("no element " + id);
    }
    ResourceOps.checkWritable(s, o, true); // the container changes too (matters for a fragment's root)
    String name = name(o);
    List<EObject> sel = List.of(o);
    ExecutionManager em = TransactionHelper.getExecutionManager(sel);
    Command cmd = new CapellaDeleteCommand(em, sel, true, true, true) {
      @Override
      protected boolean isConfirmationRequired() {
        return true;
      }

      @Override
      protected boolean confirmDeletion() {
        Ui.event(Json.obj("type", "capella-confirm", "question", "ConfirmDeleteCapellaElementDialog", "detail",
            getAllElementsToDelete().size() + " elements to delete", "answer", true));
        return true; // the browser asked
      }
    };
    if (!cmd.canExecute()) {
      return Json.obj("executed", false);
    }
    s.getTransactionalEditingDomain().getCommandStack().execute(cmd);
    DiagramOps.changes++;
    ChangeFeed.annotate("summary", "Delete " + o.eClass().getName() + " “" + name + "” from the model");
    return Json.obj("executed", true, "interactions", Ui.drainEvents());
  }

  // ------------------------------------------------------------------------------------------ select and open menu

  private static Menu open(Session s, String where, String rep, String target) throws Exception {
    IWorkbenchPage page = PlatformUI.getWorkbench().getWorkbenchWindows()[0].getActivePage();
    if ("diagram".equals(where)) {
      DDiagram d = DiagramOps.diagram(s, rep);
      DiagramEditor de = diagramEditor(s, page, rep, d);
      page.activate(de);
      GraphicalViewer gv = de.getDiagramGraphicalViewer();
      Object ep = target == null || target.isEmpty() ? gv.getContents()
          : gv.getEditPartRegistry().get(SiriusGMFHelper.getGmfView(DiagramOps.element(d, target)));
      if (!(ep instanceof EditPart)) {
        throw new IllegalArgumentException("not on the open diagram: " + target);
      }
      gv.select((EditPart) ep);
      return gv.getControl().getMenu();
    }
    Object o = element(s, target);
    if (o == null) {
      o = ModelService.descriptor(s, target); // a representation in the tree
    }
    if (o == null) {
      throw new IllegalArgumentException("no element " + target);
    }
    IViewPart v = page.showView(EXPLORER);
    page.activate(v);
    TreeViewer viewer = ((CommonNavigator) v).getCommonViewer();
    viewer.setSelection(new StructuredSelection(o), true);
    if (((IStructuredSelection) viewer.getSelection()).isEmpty()) {
      throw new IllegalStateException("Capella's explorer could not show that element");
    }
    return viewer.getControl().getMenu();
  }

  private static DiagramEditor diagramEditor(Session s, IWorkbenchPage page, String rep, DDiagram d) {
    if (editor != null && (!rep.equals(editorRep) || page.findEditor(editor.getEditorInput()) == null)) {
      closeEditor();
    }
    if (editor == null) {
      editor = DialectUIManager.INSTANCE.openEditor(s, d, new NullProgressMonitor());
      editorRep = rep;
      pump(200);
      // whatever the editor does on opening (refresh, hidden-element init) is Capella's, not the user's
      ChangeFeed.annotate("summary", "Capella's diagram editor opened “" + d.getName() + "” for a context menu");
      scheduleIdleClose();
    }
    editorUsed = System.currentTimeMillis();
    return (DiagramEditor) editor;
  }

  private static void scheduleIdleClose() {
    Display.getCurrent().timerExec((int) EDITOR_IDLE_MS, () -> {
      if (editor == null) {
        return;
      }
      if (System.currentTimeMillis() - editorUsed >= EDITOR_IDLE_MS - 1000) {
        closeEditor();
      } else {
        scheduleIdleClose();
      }
    });
  }

  static void closeEditor() {
    if (editor != null) {
      try {
        DialectUIManager.INSTANCE.closeEditor(editor, false);
      } catch (RuntimeException e) {
        // already gone
      }
      editor = null;
      editorRep = null;
    }
  }

  // --------------------------------------------------------------------------------------------------- helpers

  /** what is selected after the item ran (Show Related…, Capella Select…, a new element): semantic ids */
  private static List<Object> selectionAfter(String where) {
    List<Object> ids = new ArrayList<>();
    try {
      IWorkbenchPage page = PlatformUI.getWorkbench().getWorkbenchWindows()[0].getActivePage();
      IWorkbenchPart part = "diagram".equals(where) && editor != null ? editor : page.findView(EXPLORER);
      ISelection sel = part == null ? null : part.getSite().getSelectionProvider().getSelection();
      if (sel instanceof IStructuredSelection) {
        for (Object o : ((IStructuredSelection) sel).toList()) {
          if (o instanceof EditPart && ((EditPart) o).getModel() instanceof View) {
            o = ((View) ((EditPart) o).getModel()).getElement();
          }
          if (o instanceof DSemanticDecorator) {
            o = ((DSemanticDecorator) o).getTarget();
          }
          if (o instanceof EObject && !(o instanceof DRepresentationDescriptor)) {
            String id = EcoreUtil.getID((EObject) o);
            if (id != null && !ids.contains(id)) {
              ids.add(id);
            }
          }
        }
      }
    } catch (RuntimeException e) {
      // no selection to report
    }
    return ids;
  }

  private static String targetName(Session s, String where, String rep, String target) {
    try {
      if ("diagram".equals(where)) {
        DDiagram d = DiagramOps.diagram(s, rep);
        if (target == null || target.isEmpty()) {
          return d.getName();
        }
        DDiagramElement e = DiagramOps.element(d, target);
        return e.getTarget() == null ? e.getName() : name(e.getTarget());
      }
      EObject o = element(s, target);
      return o != null ? name(o) : ModelService.descriptor(s, target).getName();
    } catch (RuntimeException e) {
      return target;
    }
  }

  /** the model element with this id, or null (a representation's uid, say): ModelTree.find throws instead */
  private static EObject element(Session s, String id) {
    try {
      return ModelTree.find(s, id);
    } catch (IllegalArgumentException e) {
      return null;
    }
  }

  private static String name(EObject o) {
    EStructuralFeature f = o.eClass().getEStructuralFeature("name");
    Object n = f == null ? null : o.eGet(f);
    return n == null || n.toString().isEmpty() ? o.eClass().getName() : n.toString();
  }

  private static String clipboard() {
    Clipboard cb = new Clipboard(Display.getCurrent());
    try {
      Object t = cb.getContents(TextTransfer.getInstance());
      return t == null ? null : t.toString();
    } finally {
      cb.dispose();
    }
  }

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
