// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package modelspaces.capella.puppet;

import java.util.Map;

import org.eclipse.emf.ecore.EObject;
import org.eclipse.emf.ecore.resource.Resource;
import org.eclipse.emf.ecore.util.EcoreUtil;
import org.eclipse.sirius.business.api.session.Session;

import benchwrap.puppet.core.Json;
import benchwrap.puppet.core.Search;

/**
 * {@code /search} on a Capella model ({@link Search} does the ranking): the session's semantic resources, types by
 * metaclass or any supertype, rows with the element's path and layer.
 */
final class SearchOps {

  private SearchOps() {
  }

  static Object search(String aird, String query, String type, int limit) {
    Session s = ModelService.session(aird);
    return Search.search(new Search.Scope() {
      @Override
      public Iterable<Resource> resources() {
        return s.getSemanticResources();
      }

      @Override
      public boolean isA(EObject o, String t) {
        return Search.isA(o.eClass(), t);
      }

      @Override
      public String name(EObject o) {
        return ScenarioOps.name(o);
      }

      @Override
      public String id(EObject o) {
        return EcoreUtil.getID(o);
      }

      @Override
      public Map<String, Object> row(EObject o) {
        return Json.obj("id", EcoreUtil.getID(o), "name", ScenarioOps.name(o), "type", o.eClass().getName(), "path",
            HomeOps.path(o), "layer", HomeOps.layerOf(o));
      }
    }, query, type, limit);
  }
}
