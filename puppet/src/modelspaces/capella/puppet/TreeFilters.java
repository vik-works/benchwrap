// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package modelspaces.capella.puppet;

import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collection;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

import org.eclipse.jface.viewers.ViewerFilter;
import org.eclipse.ui.navigator.ICommonFilterDescriptor;
import org.eclipse.ui.navigator.INavigatorContentService;
import org.eclipse.ui.navigator.INavigatorFilterService;
import org.eclipse.ui.navigator.NavigatorContentServiceFactory;

import benchwrap.puppet.core.Json;

/**
 * Capella Project Explorer filters ("Hide technical elements", ...), exactly as the explorer defines them: we create
 * the explorer's navigator content service ({@code capella.project.explorer}) and use its filter service, so names,
 * defaults, expression and class filters (and any add-on contributions) are Capella's. Filters marked
 * visibleInUI=false and active by default are always applied (the explorer applies them too). UI thread only.
 */
final class TreeFilters {

  static final String VIEWER_ID = "capella.project.explorer";

  static final class F {
    final ICommonFilterDescriptor d;
    final ViewerFilter filter;
    final boolean ui;

    F(ICommonFilterDescriptor d, ViewerFilter filter, boolean ui) {
      this.d = d;
      this.filter = filter;
      this.ui = ui;
    }
  }

  private static Map<String, F> all;

  private TreeFilters() {
  }

  private static synchronized Map<String, F> all() {
    if (all == null) {
      INavigatorContentService svc = NavigatorContentServiceFactory.INSTANCE.createContentService(VIEWER_ID);
      INavigatorFilterService fs = svc.getFilterService();
      Map<String, F> m = new LinkedHashMap<>();
      for (ICommonFilterDescriptor d : fs.getVisibleFilterDescriptors()) {
        ViewerFilter vf = fs.getViewerFilter(d);
        if (vf != null) {
          m.put(d.getId(), new F(d, vf, visibleInUi(d)));
        }
      }
      all = m;
    }
    return all;
  }

  /** Not on the public interface; the implementation has it. Default: visible. */
  private static boolean visibleInUi(ICommonFilterDescriptor d) {
    try {
      return (Boolean) d.getClass().getMethod("isVisibleInUi").invoke(d);
    } catch (ReflectiveOperationException | RuntimeException e) {
      return true;
    }
  }

  /** The user-facing filters, for the UI's filter dialog. */
  static Object list() {
    List<Object> out = new ArrayList<>();
    all().values().stream().filter(f -> f.ui).sorted(Comparator.comparing(f -> String.valueOf(f.d.getName())))
        .forEach(f -> out.add(Json.obj("id", f.d.getId(), "name", f.d.getName(), "description", f.d.getDescription(),
            "activeByDefault", f.d.isActiveByDefault())));
    return out;
  }

  /** Active filter set for a request: {@code null} = Capella's defaults, else exactly the given user-facing ids. */
  static List<F> active(String csv) {
    Collection<String> ids = csv == null ? null : Arrays.asList(csv.split(","));
    List<F> out = new ArrayList<>();
    for (F f : all().values()) {
      boolean on = !f.ui ? f.d.isActiveByDefault() : ids == null ? f.d.isActiveByDefault() : ids.contains(f.d.getId());
      if (on) {
        out.add(f);
      }
    }
    return out;
  }

  static boolean visible(List<F> active, Object parent, Object element) {
    for (F f : active) {
      if (!select(f, parent, element)) {
        return false;
      }
    }
    return true;
  }

  /** Ids of the active filters hiding {@code element} under {@code parent}; non-UI filters reported as "internal:<id>". */
  static List<String> hiddenBy(List<F> active, Object parent, Object element) {
    List<String> out = new ArrayList<>();
    for (F f : active) {
      if (!select(f, parent, element)) {
        out.add(f.ui ? f.d.getId() : "internal:" + f.d.getId());
      }
    }
    return out;
  }

  private static boolean select(F f, Object parent, Object element) {
    try {
      return f.filter.select(null, parent, element);
    } catch (RuntimeException e) {
      return true; // a filter that needs a real viewer: don't hide
    }
  }
}
