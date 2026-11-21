// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package modelspaces.capella.puppet;

import java.util.ArrayList;
import java.util.List;

import org.eclipse.core.runtime.NullProgressMonitor;
import org.eclipse.emf.transaction.TransactionalEditingDomain;
import org.eclipse.sirius.business.api.query.IdentifiedElementQuery;
import org.eclipse.sirius.business.api.session.Session;
import org.eclipse.sirius.common.tools.api.util.MessageTranslator;
import org.eclipse.sirius.diagram.DDiagram;
import org.eclipse.sirius.diagram.description.AdditionalLayer;
import org.eclipse.sirius.diagram.description.DiagramDescription;
import org.eclipse.sirius.diagram.description.Layer;
import org.eclipse.sirius.diagram.description.filter.FilterDescription;
import org.eclipse.sirius.diagram.tools.api.command.ChangeLayerActivationCommand;
import org.eclipse.sirius.diagram.ui.tools.internal.handler.FilterUpdateTask;
import org.eclipse.emf.transaction.RecordingCommand;
import org.eclipse.gmf.runtime.notation.View;
import org.eclipse.sirius.diagram.DDiagramElement;
import org.eclipse.sirius.diagram.business.api.componentization.DiagramMappingsManager;
import org.eclipse.sirius.diagram.business.api.componentization.DiagramMappingsManagerRegistry;
import org.eclipse.sirius.diagram.business.api.helper.display.DisplayService;
import org.eclipse.sirius.diagram.business.api.helper.display.DisplayServiceManager;
import org.eclipse.sirius.diagram.ui.business.api.helper.graphicalfilters.CompositeFilterApplicationBuilder;
import org.eclipse.sirius.diagram.ui.business.api.view.SiriusGMFHelper;

import benchwrap.puppet.core.Json;
import benchwrap.puppet.core.Ui;
import benchwrap.puppet.core.ChangeFeed;

/**
 * The diagram's own visibility switches, as the editor's tab bar offers them: the description's filters (e.g. "Hide
 * Functional Exchanges") and its optional layers. Toggling one is the editor's command (one undoable step); Sirius
 * then recomputes which elements are visible, nothing is deleted.
 */
final class FilterOps {

  private FilterOps() {
  }

  static Object list(String aird, String rep) {
    Session s = ModelService.session(aird);
    DDiagram d = DiagramOps.diagram(s, rep);
    DiagramDescription desc = d.getDescription();
    List<Object> filters = new ArrayList<>();
    for (FilterDescription f : desc.getFilters()) {
      filters.add(Json.obj("name", f.getName(), "label", label(f), "active", d.getActivatedFilters().contains(f)));
    }
    List<Object> layers = new ArrayList<>();
    for (Layer l : desc.getAdditionalLayers()) {
      if (l instanceof AdditionalLayer && ((AdditionalLayer) l).isOptional()) {
        layers.add(Json.obj("name", l.getName(), "label", label(l), "active", active(d, l)));
      }
    }
    return Json.obj("filters", filters, "layers", layers);
  }

  static Object set(String aird, String rep, String kind, String name, boolean on) {
    Session s = ModelService.session(aird);
    DDiagram d = DiagramOps.diagram(s, rep);
    DiagramDescription desc = d.getDescription();
    TransactionalEditingDomain domain = s.getTransactionalEditingDomain();
    String what;
    if ("layer".equals(kind)) {
      Layer layer = null;
      for (Layer l : desc.getAdditionalLayers()) {
        if (name.equals(l.getName())) {
          layer = l;
        }
      }
      if (layer == null) {
        throw new IllegalArgumentException("no layer " + name);
      }
      what = "layer “" + label(layer) + "”";
      if (active(d, layer) == on) {
        return Json.obj("changed", false);
      }
      Layer l0 = layer;
      domain.getCommandStack().execute(new RecordingCommand(domain, (on ? "Show " : "Hide ") + what) {
        @Override
        protected void doExecute() {
          new ChangeLayerActivationCommand(domain, d, l0, new NullProgressMonitor()).execute();
          updateVisibility(s, d);
        }
      });
    } else {
      FilterDescription filter = null;
      for (FilterDescription f : desc.getFilters()) {
        if (name.equals(f.getName())) {
          filter = f;
        }
      }
      if (filter == null) {
        throw new IllegalArgumentException("no filter " + name);
      }
      what = "filter “" + label(filter) + "”";
      if (d.getActivatedFilters().contains(filter) == on) {
        return Json.obj("changed", false);
      }
      FilterUpdateTask task = new FilterUpdateTask(d, filter, on);
      domain.getCommandStack().execute(new RecordingCommand(domain, (on ? "Activate " : "Deactivate ") + what) {
        @Override
        protected void doExecute() {
          try {
            task.execute();
          } catch (Exception e) {
            throw new IllegalStateException(e);
          }
          updateVisibility(s, d);
        }
      });
    }
    DiagramOps.changes++;
    ChangeFeed.annotate("summary", (on ? "Turn on " : "Turn off ") + what + " in diagram “" + d.getName() + "”");
    return Json.obj("changed", true, "interactions", Ui.drainEvents());
  }

  /**
   * What the editor's listeners do after a filter or layer change (FilterListener, VisibilityUpdater,
   * NotationVisibilityUpdater): apply composite filters, recompute each element's visibility, mirror it on the GMF views
   * (and their note attachments). Headless nobody installs those listeners, so we run the same steps in the command.
   */
  static void updateVisibility(Session s, DDiagram d) {
    new CompositeFilterApplicationBuilder(d).computeCompositeFilterApplications();
    DisplayService ds = DisplayServiceManager.INSTANCE.getDisplayService();
    DiagramMappingsManager mm = DiagramMappingsManagerRegistry.INSTANCE.getDiagramMappingsManager(s, d);
    ds.activateCache();
    try {
      for (DDiagramElement e : d.getDiagramElements()) {
        boolean v = ds.computeVisibility(mm, d, e);
        if (e.isVisible() != v) {
          e.setVisible(v);
        }
        View view = SiriusGMFHelper.getGmfView(e);
        if (view != null && view.isVisible() != v) {
          view.setVisible(v);
          for (Object o : view.getSourceEdges()) {
            if (o instanceof View && "NoteAttachment".equals(((View) o).getType())) {
              ((View) o).setVisible(v);
            }
          }
          for (Object o : view.getTargetEdges()) {
            if (o instanceof View && "NoteAttachment".equals(((View) o).getType())) {
              ((View) o).setVisible(v);
            }
          }
        }
      }
    } finally {
      ds.deactivateCache();
    }
  }

  private static boolean active(DDiagram d, Layer l) {
    return d.getActivatedLayers().contains(l) || d.getActivatedTransientLayers().contains(l);
  }

  private static String label(org.eclipse.sirius.viewpoint.description.IdentifiedElement e) {
    String l = MessageTranslator.INSTANCE.getMessage(e, new IdentifiedElementQuery(e).getLabel());
    return l == null || l.isEmpty() ? e.getName() : l;
  }
}
