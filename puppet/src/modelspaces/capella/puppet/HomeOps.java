// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package modelspaces.capella.puppet;

import java.lang.reflect.Method;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;

import org.eclipse.core.runtime.IConfigurationElement;
import org.eclipse.core.runtime.Platform;
import org.eclipse.emf.common.util.TreeIterator;
import org.eclipse.emf.ecore.EObject;
import org.eclipse.emf.ecore.resource.Resource;
import org.eclipse.emf.ecore.util.EcoreUtil;
import org.eclipse.sirius.business.api.dialect.DialectManager;
import org.eclipse.sirius.business.api.session.Session;
import org.eclipse.sirius.viewpoint.DRepresentationDescriptor;
import org.eclipse.sirius.viewpoint.description.RepresentationDescription;
import org.polarsys.capella.core.data.capellamodeller.Project;
import org.polarsys.capella.core.data.cs.BlockArchitecture;
import org.polarsys.capella.core.data.interaction.AbstractCapability;
import org.polarsys.capella.core.sirius.analysis.commands.NewScenarioRepresentationCommand;
import org.eclipse.sirius.business.api.query.DRepresentationQuery;
import org.eclipse.sirius.viewpoint.DRepresentation;

import benchwrap.puppet.core.Json;
import benchwrap.puppet.core.Ui;

/**
 * Capella's home screen (the Activity Explorer) as data: its pages (one per ARCADIA layer), sections (the method's
 * steps) and activities, read from the extension registry, so titles, order and descriptions are Capella's own and
 * follow Capella upgrades. Each "New … diagram" activity is matched to its representation description and lists the
 * existing representations of that kind in that layer; anything else in the layer goes to "other".
 *
 * Creation goes through the activity's own adapter for the default target (Capella's {@code getModelElement}); when
 * that needs a choice (e.g. which capability a scenario belongs to: a dialog on the desktop, cancelled here by the
 * dialog watchdog) the caller gets the candidates instead and asks the user.
 */
final class HomeOps {

  private static final String EP = "org.eclipse.amalgam.explorer.activity.ui.";
  private static final Map<String, String> LAYER = Map.of( //
      "operational.analysis", "OperationalAnalysis", //
      "system.analysis", "SystemAnalysis", //
      "logical.architecture", "LogicalArchitecture", //
      "physical.architecture", "PhysicalArchitecture", //
      "epbs", "EPBSArchitecture");
  private static final Map<String, String> SHORT = Map.of("OperationalAnalysis", "OA", "SystemAnalysis", "SA",
      "LogicalArchitecture", "LA", "PhysicalArchitecture", "PA", "EPBSArchitecture", "EPBS");

  private HomeOps() {
  }

  /** activity id -> its adapter (instantiated once; they are stateless apart from the root they are built with) */
  private static final Map<String, Object> adapters = new HashMap<>();

  static Object home(String aird) {
    Session s = ModelService.session(aird);

    // representations by layer and description name
    Map<String, List<DRepresentationDescriptor>> byLayerKind = new HashMap<>();
    Map<String, Set<DRepresentationDescriptor>> unclaimed = new LinkedHashMap<>();
    for (DRepresentationDescriptor d : DialectManager.INSTANCE.getAllRepresentationDescriptors(s)) {
      String layer = layerOf(d.getTarget());
      RepresentationDescription rd = d.getDescription();
      String kind = rd == null ? "?" : rd.getName();
      byLayerKind.computeIfAbsent(layer + "|" + kind, k -> new ArrayList<>()).add(d);
      unclaimed.computeIfAbsent(layer, k -> new HashSet<>()).add(d);
    }

    List<Object> pages = new ArrayList<>();
    for (IConfigurationElement page : sorted(Platform.getExtensionRegistry().getConfigurationElementsFor(EP + "pagesProvider"), "Page")) {
      String pid = page.getAttribute("id");
      String layer = layerOfPage(pid);
      if (layer == null) {
        continue;
      }
      List<IConfigurationElement> sections = new ArrayList<>(List.of(page.getChildren("Section")));
      for (IConfigurationElement x : Platform.getExtensionRegistry().getConfigurationElementsFor(EP + "sectionsProvider")) {
        if ("Section".equals(x.getName()) && pid.equals(x.getAttribute("pageId"))) {
          sections.add(x);
        }
      }
      sections.sort(Comparator.comparingInt(HomeOps::index));
      List<Object> secs = new ArrayList<>();
      for (IConfigurationElement sec : sections) {
        String sid = sec.getAttribute("id");
        List<IConfigurationElement> acts = new ArrayList<>(List.of(sec.getChildren("Activity")));
        for (IConfigurationElement x : Platform.getExtensionRegistry().getConfigurationElementsFor(EP + "activitiesProvider")) {
          if ("Activity".equals(x.getName()) && sid.equals(x.getAttribute("sectionId"))) {
            acts.add(x);
          }
        }
        acts.sort(Comparator.comparingInt(HomeOps::index));
        List<Object> out = new ArrayList<>();
        for (IConfigurationElement a : acts) {
          Map<String, Object> m = new LinkedHashMap<>();
          m.put("id", key(a)); // Capella reuses some activity ids: the adapter class is the identity
          m.put("label", a.getAttribute("name"));
          m.put("doc", description(a));
          Object ad = adapter(a);
          Set<String> kinds = representationNames(ad);
          if (kinds == null || kinds.isEmpty()) {
            m.put("kind", "action");
          } else {
            m.put("kind", "new");
            m.put("representations", new ArrayList<>(kinds));
            List<Object> reps = new ArrayList<>();
            for (String k : kinds) {
              for (DRepresentationDescriptor d : byLayerKind.getOrDefault(layer + "|" + k, List.of())) {
                reps.add(rep(d));
                Set<DRepresentationDescriptor> u = unclaimed.get(layer);
                if (u != null) {
                  u.remove(d);
                }
              }
            }
            m.put("existing", reps);
          }
          out.add(m);
        }
        secs.add(Json.obj("id", sid, "label", sec.getAttribute("name"), "doc", description(sec), "activities", out));
      }
      pages.add(Json.obj("id", pid, "label", page.getAttribute("tabName"), "title", page.getAttribute("title"), "layer",
          layer, "short", layer == null ? null : SHORT.get(layer), "doc", description(page), "sections", secs));
    }

    // representations no activity claimed, per layer (and those outside the layers)
    Map<String, Object> other = new LinkedHashMap<>();
    for (Map.Entry<String, Set<DRepresentationDescriptor>> e : unclaimed.entrySet()) {
      List<Object> reps = new ArrayList<>();
      e.getValue().stream().sorted(Comparator.comparing(d -> String.valueOf(d.getName()))).forEach(d -> reps.add(rep(d)));
      if (!reps.isEmpty()) {
        other.put(e.getKey(), reps);
      }
    }
    return Json.obj("pages", pages, "other", other);
  }

  /** Create through an activity: its default target, else the candidates to choose from. */
  static Object create(String aird, String activity, String target, String name) {
    Session s = ModelService.session(aird);
    IConfigurationElement a = find(activity);
    Object ad = adapter(a);
    Set<String> kinds = representationNames(ad);
    if (kinds == null || kinds.isEmpty()) {
      throw new IllegalArgumentException("not a diagram activity: " + activity);
    }
    String kind = kinds.iterator().next();
    boolean scenario = isScenarioActivity(ad);
    EObject on = target == null ? null : ModelTree.find(s, target);
    if (on == null) {
      try {
        Method gm = method(ad.getClass(), "getModelElement", EObject.class);
        gm.setAccessible(true);
        Object r = gm.invoke(ad, project(s));
        on = r instanceof EObject ? (EObject) r : null;
      } catch (ReflectiveOperationException | RuntimeException e) {
        on = null; // needs a choice (the desktop opens a dialog here)
      }
      Ui.drainEvents(); // a dialog the watchdog cancelled is not news for the caller
      if (on == null || !(scenario ? on instanceof AbstractCapability : canCreate(s, on, kind))) {
        return Json.obj("needsTarget", true, "kind", kind, "what", scenario ? "capability" : "owner", "candidates",
            candidates(s, layerOfActivity(a), kind, scenario));
      }
    }
    if (scenario) {
      // as the desktop does: a new Scenario in the capability, and the diagram on it (Capella's own command)
      if (!(on instanceof AbstractCapability)) {
        throw new IllegalArgumentException("a scenario belongs to a capability");
      }
      RepresentationDescription rd = description(s, on, kind);
      String n = name == null || name.isBlank() ? defaultName(on, rd) : name;
      AbstractCapability cap = (AbstractCapability) on;
      NewScenarioRepresentationCommand cmd = new NewScenarioRepresentationCommand(n, cap, rd, s);
      org.eclipse.emf.transaction.TransactionalEditingDomain domain = s.getTransactionalEditingDomain();
      domain.getCommandStack().execute(new org.eclipse.emf.transaction.RecordingCommand(domain, "New " + kind) {
        @Override
        protected void doExecute() {
          cmd.run();
        }
      });
      DRepresentation r = cmd.getRepresentation();
      if (r == null) {
        throw new IllegalStateException("Capella did not create the scenario");
      }
      DiagramOps.changes++;
      DRepresentationDescriptor desc = new DRepresentationQuery(r).getRepresentationDescriptor();
      if (r instanceof org.eclipse.sirius.diagram.DDiagram) {
        DiagramOps.ensureFresh(s, (org.eclipse.sirius.diagram.DDiagram) r);
      }
      return Json.obj("uid", desc.getUid(), "name", desc.getName(), "kind", kind, "interactions", Ui.drainEvents());
    }
    return PaletteOps.create(aird, EcoreUtil.getID(on), kind, name);
  }

  private static boolean isScenarioActivity(Object ad) {
    for (Class<?> k = ad.getClass(); k != null; k = k.getSuperclass()) {
      if (k.getSimpleName().equals("AbstractNewScenarioDiagramAdapter")) {
        return true;
      }
    }
    return false;
  }

  private static RepresentationDescription description(Session s, EObject on, String kind) {
    for (org.eclipse.sirius.viewpoint.description.Viewpoint vp : s.getSelectedViewpoints(false)) {
      for (RepresentationDescription rd : vp.getOwnedRepresentations()) {
        if (kind.equals(rd.getName())) {
          return rd;
        }
      }
    }
    throw new IllegalArgumentException("no representation description " + kind);
  }

  /** Capella's default name: the description's title expression on the element (what the desktop's name dialog proposes). */
  private static String defaultName(EObject on, RepresentationDescription rd) {
    String te = rd.getTitleExpression();
    if (te != null && !te.isBlank()) {
      try {
        String v = org.eclipse.sirius.tools.api.interpreter.InterpreterUtil.getInterpreter(on).evaluateString(on, te);
        if (v != null && !v.isBlank()) {
          return v;
        }
      } catch (Exception e) {
        // fall through
      }
    }
    return "New " + rd.getName();
  }

  private static List<Object> candidates(Session s, String layer, String kind, boolean capabilities) {
    List<Object> out = new ArrayList<>();
    Project p = project(s);
    if (p == null) {
      return out;
    }
    TreeIterator<EObject> it = p.eAllContents();
    while (it.hasNext() && out.size() < 300) {
      EObject o = it.next();
      if (o instanceof BlockArchitecture && layer != null && !layer.equals(o.eClass().getName())) {
        it.prune();
        continue;
      }
      if (capabilities ? o instanceof AbstractCapability : canCreate(s, o, kind)) {
        out.add(Json.obj("id", EcoreUtil.getID(o), "name", ScenarioOps.name(o), "type", o.eClass().getName(), "path",
            path(o)));
      }
    }
    return out;
  }

  private static boolean canCreate(Session s, EObject o, String kind) {
    for (RepresentationDescription rd : DialectManager.INSTANCE.getAvailableRepresentationDescriptions(
        s.getSelectedViewpoints(false), o)) {
      if (kind.equals(rd.getName()) && DialectManager.INSTANCE.canCreate(o, rd)) {
        return true;
      }
    }
    return false;
  }

  static String path(EObject o) {
    List<String> parts = new ArrayList<>();
    for (EObject c = o.eContainer(); c != null && !(c instanceof Project); c = c.eContainer()) {
      String n = ScenarioOps.name(c);
      if (n != null && !n.isEmpty()) {
        parts.add(0, n);
      }
    }
    return String.join(" › ", parts);
  }

  private static Object rep(DRepresentationDescriptor d) {
    EObject t = d.getTarget();
    return Json.obj("uid", d.getUid(), "name", d.getName(), "kind",
        d.getDescription() == null ? null : d.getDescription().getName(), "diagram",
        d.getDescription() instanceof org.eclipse.sirius.diagram.description.DiagramDescription, "targetId",
        t == null ? null : EcoreUtil.getID(t), "target", t == null ? null : ScenarioOps.name(t));
  }

  private static Project project(Session s) {
    for (Resource r : s.getSemanticResources()) {
      for (EObject o : r.getContents()) {
        if (o instanceof Project) {
          return (Project) o;
        }
      }
    }
    return null;
  }

  static String layerOf(EObject o) {
    for (EObject c = o; c != null; c = c.eContainer()) {
      if (c instanceof BlockArchitecture) {
        return c.eClass().getName();
      }
    }
    return null;
  }

  private static String layerOfPage(String pageId) {
    for (Map.Entry<String, String> e : LAYER.entrySet()) {
      if (pageId != null && pageId.endsWith("." + e.getKey())) {
        return e.getValue();
      }
    }
    return null;
  }

  private static String layerOfActivity(IConfigurationElement a) {
    for (Object p = a.getParent(); p instanceof IConfigurationElement; p = ((IConfigurationElement) p).getParent()) {
      IConfigurationElement e = (IConfigurationElement) p;
      if ("Page".equals(e.getName())) {
        return layerOfPage(e.getAttribute("id"));
      }
      if ("Section".equals(e.getName()) && e.getAttribute("pageId") != null) {
        return layerOfPage(e.getAttribute("pageId"));
      }
    }
    return null;
  }

  private static IConfigurationElement find(String activityId) {
    for (String ep : List.of("pagesProvider", "activitiesProvider", "sectionsProvider")) {
      for (IConfigurationElement e : Platform.getExtensionRegistry().getConfigurationElementsFor(EP + ep)) {
        IConfigurationElement f = find(e, activityId);
        if (f != null) {
          return f;
        }
      }
    }
    throw new IllegalArgumentException("no activity " + activityId);
  }

  private static String key(IConfigurationElement a) {
    return a.getAttribute("class");
  }

  private static IConfigurationElement find(IConfigurationElement e, String id) {
    if ("Activity".equals(e.getName()) && id.equals(key(e))) {
      return e;
    }
    for (IConfigurationElement c : e.getChildren()) {
      IConfigurationElement f = find(c, id);
      if (f != null) {
        return f;
      }
    }
    return null;
  }

  private static Object adapter(IConfigurationElement a) {
    String id = key(a);
    if (!adapters.containsKey(id)) {
      Object ad = null;
      try {
        ad = a.createExecutableExtension("class");
      } catch (Exception | LinkageError e) {
        ad = null;
      }
      adapters.put(id, ad);
    }
    return adapters.get(id);
  }

  @SuppressWarnings("unchecked")
  private static Set<String> representationNames(Object ad) {
    if (ad == null) {
      return null;
    }
    try {
      Method m = method(ad.getClass(), "getRepresentationNames");
      Object r = m.invoke(ad);
      return r instanceof Set ? new java.util.LinkedHashSet<>((Set<String>) r) : null;
    } catch (ReflectiveOperationException | RuntimeException e) {
      return null; // not a "new representation" activity
    }
  }

  private static Method method(Class<?> c, String name, Class<?>... args) throws NoSuchMethodException {
    for (Class<?> k = c; k != null; k = k.getSuperclass()) {
      try {
        return k.getDeclaredMethod(name, args);
      } catch (NoSuchMethodException e) {
        // up
      }
    }
    throw new NoSuchMethodException(name);
  }

  private static List<IConfigurationElement> sorted(IConfigurationElement[] all, String name) {
    List<IConfigurationElement> out = new ArrayList<>();
    for (IConfigurationElement e : all) {
      if (name.equals(e.getName())) {
        out.add(e);
      }
    }
    out.sort(Comparator.comparingInt(HomeOps::index));
    return out;
  }

  private static int index(IConfigurationElement e) {
    try {
      return Integer.parseInt(e.getAttribute("index").trim());
    } catch (RuntimeException ex) {
      return 999;
    }
  }

  private static String description(IConfigurationElement e) {
    IConfigurationElement[] d = e.getChildren("Description");
    if (d.length == 0 || d[0].getValue() == null) {
      return null;
    }
    String v = d[0].getValue().replaceAll("\\s+", " ") // HTML-ish: paragraphs to line breaks, tags out
        .replaceAll("(?i)</p>\\s*<p>|<br\\s*/?>", "\n").replaceAll("<[^>]+>", "").replace("&nbsp;", " ")
        .replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">").strip();
    return v.isEmpty() || v.startsWith("%") ? null : v;
  }
}
