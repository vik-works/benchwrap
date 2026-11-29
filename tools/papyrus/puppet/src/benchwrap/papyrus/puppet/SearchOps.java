// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package benchwrap.papyrus.puppet;

import java.util.ArrayList;
import java.util.List;
import java.util.Map;

import org.eclipse.emf.ecore.EObject;
import org.eclipse.emf.ecore.resource.Resource;
import org.eclipse.uml2.uml.Element;
import org.eclipse.uml2.uml.Stereotype;

import benchwrap.puppet.core.Json;
import benchwrap.puppet.core.Search;

/**
 * {@code /search} on a Papyrus model ({@link Search} does the ranking: exact names first, then prefixes, then
 * substrings; shorter paths win ties). {@code type} matches the metaclass or any supertype
 * ("Classifier" finds Blocks) or an applied stereotype or any of its generals ("Block", "Requirement").
 * {@code layer}: the element's top-level package below the model (Capella's layer has no UML counterpart).
 */
final class SearchOps {

  private SearchOps() {
  }

  static Object search(String di, String query, String type, int limit) {
    ModelService.Session s = ModelService.session(di);
    return Search.search(new Search.Scope() {
      @Override
      public Iterable<Resource> resources() {
        List<Resource> out = new ArrayList<>();
        for (Resource r : new ArrayList<>(s.modelSet.getResources())) {
          if (r.getURI().isPlatformResource() && "uml".equals(r.getURI().fileExtension())) {
            out.add(r);
          }
        }
        return out;
      }

      @Override
      public boolean prune(EObject o) {
        return !(o instanceof Element); // stereotype applications, annotations' contents
      }

      @Override
      public boolean isA(EObject o, String t) {
        return SearchOps.isA(o, t);
      }

      @Override
      public String name(EObject o) {
        return ModelService.name(o);
      }

      @Override
      public String id(EObject o) {
        return ModelService.id(o);
      }

      @Override
      public Map<String, Object> row(EObject o) {
        return Json.obj("id", ModelService.id(o), "name", ModelService.name(o), "type", ModelService.typeName(o),
            "path", path(o), "layer", layer(o), "metaclass", o.eClass().getName(), "icon", Icons.key(s, o));
      }
    }, query, type, limit);
  }

  static String path(EObject o) {
    List<String> parts = new ArrayList<>();
    for (EObject c = o.eContainer(); c != null; c = c.eContainer()) {
      String n = ModelService.name(c);
      if (n != null && !n.isEmpty()) {
        parts.add(0, n);
      }
    }
    return String.join(" › ", parts);
  }

  private static String layer(EObject o) {
    EObject top = o;
    while (top.eContainer() != null && top.eContainer().eContainer() != null) {
      top = top.eContainer();
    }
    return top == o || top.eContainer() == null ? null : ModelService.name(top);
  }

  static boolean isA(EObject o, String type) {
    if (Search.isA(o.eClass(), type)) {
      return true;
    }
    for (Stereotype st : ((Element) o).getAppliedStereotypes()) {
      if (st.getName().equalsIgnoreCase(type) || st.getQualifiedName().equalsIgnoreCase(type)) {
        return true;
      }
      for (org.eclipse.uml2.uml.Classifier g : st.allParents()) {
        if (type.equalsIgnoreCase(g.getName())) {
          return true;
        }
      }
    }
    return false;
  }
}
