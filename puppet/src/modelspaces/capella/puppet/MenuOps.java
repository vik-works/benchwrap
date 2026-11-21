package modelspaces.capella.puppet;

import java.util.ArrayList;
import java.util.List;

import org.eclipse.emf.ecore.EObject;
import org.eclipse.jface.action.IContributionItem;
import org.eclipse.jface.viewers.StructuredSelection;
import org.eclipse.jface.viewers.TreeViewer;
import org.eclipse.sirius.business.api.session.Session;
import org.eclipse.swt.SWT;
import org.eclipse.swt.widgets.Control;
import org.eclipse.swt.widgets.Menu;
import org.eclipse.swt.widgets.MenuItem;
import org.eclipse.ui.IViewPart;
import org.eclipse.ui.IWorkbenchPage;
import org.eclipse.ui.PlatformUI;
import org.eclipse.ui.navigator.CommonNavigator;

/**
 * Capella's own context menus, read from the real widgets: select the element in Capella's Project Explorer (in the
 * hidden workbench window), let the popup menu populate itself as it does before it shows (SWT.Show runs every
 * contribution: Capella's, Sirius', the add-ons'), and walk the items. Nothing is rebuilt by hand.
 */
final class MenuOps {

  private MenuOps() {
  }

  static final String EXPLORER = "capella.project.explorer";

  static Object explorerMenu(String aird, String id) throws Exception {
    Session s = ModelService.session(aird);
    EObject o = ModelTree.find(s, id);
    if (o == null) {
      throw new IllegalArgumentException("no element " + id);
    }
    IWorkbenchPage page = PlatformUI.getWorkbench().getWorkbenchWindows()[0].getActivePage();
    IViewPart v = page.showView(EXPLORER);
    CommonNavigator nav = (CommonNavigator) v;
    TreeViewer viewer = nav.getCommonViewer();
    long t0 = System.nanoTime();
    viewer.setSelection(new StructuredSelection(o), true);
    int selected = ((StructuredSelection) viewer.getSelection()).size();
    Control c = viewer.getControl();
    Menu m = c.getMenu();
    if (m == null) {
      return Json.obj("selected", selected, "menu", null);
    }
    List<Object> items = walk(m, 0);
    return Json.obj("selected", selected, "ms", (System.nanoTime() - t0) / 1_000_000, "items", items);
  }

  /** The diagram editor's popup menu for one diagram element: the real editor is opened (and kept) in the hidden window. */
  static Object diagramMenu(String aird, String rep, String uid) throws Exception {
    Session s = ModelService.session(aird);
    org.eclipse.sirius.diagram.DDiagram d = DiagramOps.diagram(s, rep);
    org.eclipse.sirius.diagram.DDiagramElement e = uid == null ? null : DiagramOps.element(d, uid);
    long t0 = System.nanoTime();
    org.eclipse.ui.IEditorPart ed = org.eclipse.sirius.ui.business.api.dialect.DialectUIManager.INSTANCE.openEditor(s, d,
        new org.eclipse.core.runtime.NullProgressMonitor());
    long openMs = (System.nanoTime() - t0) / 1_000_000;
    org.eclipse.gmf.runtime.diagram.ui.parts.DiagramEditor de = (org.eclipse.gmf.runtime.diagram.ui.parts.DiagramEditor) ed;
    org.eclipse.gef.GraphicalViewer gv = de.getDiagramGraphicalViewer();
    Object ep = e == null ? gv.getContents()
        : gv.getEditPartRegistry().get(org.eclipse.sirius.diagram.ui.business.api.view.SiriusGMFHelper.getGmfView(e));
    if (ep == null) {
      return Json.obj("openMs", openMs, "error", "no edit part");
    }
    gv.select((org.eclipse.gef.EditPart) ep);
    Menu m = gv.getControl().getMenu();
    List<Object> items = m == null ? null : walk(m, 0);
    return Json.obj("openMs", openMs, "ms", (System.nanoTime() - t0) / 1_000_000 - openMs, "editPart",
        ep.getClass().getSimpleName(), "items", items);
  }

  private static List<Object> walk(Menu m, int depth) {
    m.notifyListeners(SWT.Show, new org.eclipse.swt.widgets.Event());
    List<Object> out = new ArrayList<>();
    for (MenuItem it : m.getItems()) {
      if ((it.getStyle() & SWT.SEPARATOR) != 0) {
        out.add(Json.obj("sep", true));
        continue;
      }
      Object data = it.getData();
      String cid = data instanceof IContributionItem ? ((IContributionItem) data).getId() : null;
      String text = it.getText();
      String label = text.replace("&", "").replaceAll("\t.*$", "");
      Menu sub = it.getMenu();
      out.add(Json.obj("label", label, "id", cid, "enabled", it.isEnabled(), "kind",
          data == null ? null : data.getClass().getSimpleName(), "children",
          sub != null && depth < 3 ? walk(sub, depth + 1) : null));
    }
    m.notifyListeners(SWT.Hide, new org.eclipse.swt.widgets.Event());
    return out;
  }
}
