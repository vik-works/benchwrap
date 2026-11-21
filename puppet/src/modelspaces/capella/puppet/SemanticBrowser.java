// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package modelspaces.capella.puppet;

import java.util.ArrayList;
import java.util.List;
import java.util.Map;

import org.eclipse.emf.ecore.EObject;
import org.eclipse.jface.viewers.ITreeContentProvider;
import org.eclipse.sirius.business.api.session.Session;
import org.eclipse.sirius.viewpoint.DRepresentationDescriptor;
import org.polarsys.capella.common.ui.toolkit.browser.category.ICategory;
import org.polarsys.capella.common.ui.toolkit.browser.content.provider.wrapper.BrowserElementWrapper;
import org.polarsys.capella.common.ui.toolkit.browser.content.provider.wrapper.CategoryWrapper;
import org.polarsys.capella.core.ui.semantic.browser.model.SemanticBrowserModel;
import org.polarsys.capella.core.ui.semantic.browser.sirius.content.provider.SiriusSemanticBrowserContentProviderFactory;

import benchwrap.puppet.core.Json;

/**
 * Capella's Semantic Browser, headless: the very content providers its view uses (Referencing / Current /
 * Referenced, with Capella's curated categories and queries, diagrams included), serialized one level deep:
 * categories (and sub-categories) with their elements. Elements are not expanded further; the client browses by
 * selecting one.
 */
final class SemanticBrowser {

  private static final int MAX_ITEMS = 500;
  private static final int MAX_DEPTH = 4;

  private SemanticBrowser() {
  }

  static Object browse(String aird, String id) {
    Session s = ModelService.session(aird);
    EObject o = ModelTree.find(s, id);
    SiriusSemanticBrowserContentProviderFactory f = new SiriusSemanticBrowserContentProviderFactory();
    SemanticBrowserModel model = new SemanticBrowserModel();
    model.setShowDiagrams(true);
    f.setModel(model);
    long t = System.nanoTime();
    Map<String, Object> out = Json.obj("id", id, "element", ModelTree.ref(o), //
        "referencing", column(f.getReferencingContentProvider(), o, false), //
        "current", column(f.getCurrentContentProvider(), o, true), //
        "referenced", column(f.getReferencedContentProvider(), o, false));
    out.put("ms", (System.nanoTime() - t) / 1_000_000);
    return out;
  }

  private static List<Object> column(ITreeContentProvider cp, EObject o, boolean current) {
    try {
      cp.inputChanged(null, null, o);
      Object[] top = cp.getElements(o);
      if (current && top.length == 1 && top[0] instanceof BrowserElementWrapper
          && ((BrowserElementWrapper) top[0]).getElement() == o) {
        top = cp.getChildren(top[0]); // the current column's root is the element itself
      }
      List<Object> out = new ArrayList<>();
      for (Object w : top) {
        Object item = item(cp, w, 0);
        if (item != null) {
          out.add(item);
        }
      }
      return out;
    } finally {
      try {
        cp.inputChanged(null, o, null);
        cp.dispose();
      } catch (RuntimeException e) {
        // a provider that cannot dispose without a viewer must not fail the request
      }
    }
  }

  private static Object item(ITreeContentProvider cp, Object w, int depth) {
    if (w instanceof CategoryWrapper) {
      ICategory c = (ICategory) ((CategoryWrapper) w).getElement();
      List<Object> items = new ArrayList<>();
      int total = 0;
      if (depth < MAX_DEPTH) {
        for (Object child : cp.getChildren(w)) {
          if (total++ < MAX_ITEMS) {
            Object i = item(cp, child, depth + 1);
            if (i != null) {
              items.add(i);
            }
          }
        }
      }
      return Json.obj("category", c.getName(), "items", items, "total", total);
    }
    Object e = w instanceof BrowserElementWrapper ? ((BrowserElementWrapper) w).getElement() : w;
    if (e instanceof DRepresentationDescriptor) {
      DRepresentationDescriptor d = (DRepresentationDescriptor) e;
      return Json.obj("kind", "representation", "id", d.getUid(), "name", d.getName(), "type",
          d.getDescription() == null ? null : d.getDescription().getName(), "icon", Icons.key(d));
    }
    if (e instanceof EObject) {
      Map<String, Object> r = ModelTree.ref((EObject) e);
      r.put("kind", "object");
      return r;
    }
    return e == null ? null : Json.obj("kind", "value", "name", String.valueOf(e));
  }
}
