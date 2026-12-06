// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package benchwrap.papyrus.puppet;

import java.io.IOException;
import java.util.List;
import java.util.Map;
import java.util.Set;

import org.eclipse.emf.common.command.CommandStack;
import org.eclipse.emf.edit.domain.EditingDomain;

import benchwrap.puppet.core.Json;
import benchwrap.puppet.core.Server;
import benchwrap.puppet.core.Tool;
import benchwrap.puppet.core.Ui;
import benchwrap.puppet.core.Undo;

/**
 * The Papyrus side of the puppet's HTTP/JSON surface, following the Capella puppet's contract (core/docs/puppet-api.md);
 * {@link Server} serves it, with the core routes. Every model route runs serialized on the UI thread
 * ({@link Ui#call}), and one request is one change-feed entry and one undo step. The model handle parameter is
 * {@code model}, with {@code di} and {@code aird} as aliases. See tools/papyrus/puppet/README.md for the route list and the
 * deviations.
 */
final class PuppetServer implements Tool {

  static final PuppetServer TOOL = new PuppetServer();

  static final String TOOL_VERSION = "7.1.0";
  /** What actually works here (the /capabilities contract agreed with the app). */
  static final List<String> FEATURES = List.of("tree", "object", "search", "diagrams", "svg", "set", "undo", "changes",
      "move", "delete", "creatable", "createDiagram", "drop", "palette", "resources", "notation", "layout", "route",
      "menus", "stmTexts", "sequenceViews", "diagramFrame");
  /** Routes whose transactions are consequences, never published as changes (and folded into the undo step before). */
  static final Set<String> READ_ONLY = Set.of("/palette", "/search", "/svg", "/svgmap", "/notation", "/tree", "/object",
      "/diagrams", "/icon", "/models", "/stats", "/health", "/save", "/changes", "/capabilities", "/creatable",
      "/diagramKinds", "/toolTargets", "/dropTargets", "/stack", "/menu");

  private PuppetServer() {
  }

  static synchronized void start(int port, long t0) throws IOException {
    if (Server.listening()) {
      return;
    }
    Server.use(TOOL);
    Server.listen(port);
    ModelService.startupMillis = System.currentTimeMillis() - t0;
    PuppetApplication.log("listening on :" + port + " (startup " + ModelService.startupMillis + " ms)");
  }

  static synchronized void stop() {
    Server.stop();
  }

  @Override
  public Map<String, Object> health() {
    return Json.obj("ok", true, "mode", "headless", "product", "papyrus");
  }

  @Override
  public Map<String, Object> capabilities() {
    return Json.obj("tool", "papyrus", "toolName", "Papyrus SysML", "toolVersion", TOOL_VERSION, "modelHandle", "di",
        "modelFiles", List.of(".di"), "features", FEATURES);
  }

  @Override
  public Object stats() {
    return ModelService.stats();
  }

  @Override
  public void shutdown() {
    PuppetApplication.requestShutdown();
  }

  /** The model handle: {@code model}, {@code di} or {@code aird} (a sibling .aird path maps to its .di). */
  @Override
  public String model(Map<String, String> q) {
    String v = q.get("model");
    if (v == null || v.isEmpty()) {
      v = q.get("di");
    }
    if (v == null || v.isEmpty()) {
      v = q.get("aird");
    }
    if (v == null || v.isEmpty()) {
      throw new IllegalArgumentException("missing parameter: model (or di, aird)");
    }
    if (v.endsWith(".aird") && !ModelService.sessions.containsKey(v)) {
      v = v.substring(0, v.length() - ".aird".length()) + ".di";
    }
    return v;
  }

  /** Attribution, opaque: the backend forwards X-Puppet-User/-Client; X-User/X-Client-Id are accepted too. */
  @Override
  public List<String> userHeaders() {
    return List.of("X-Puppet-User", "X-User");
  }

  @Override
  public List<String> clientHeaders() {
    return List.of("X-Puppet-Client", "X-Client-Id");
  }

  @Override
  public Set<String> readOnlyRoutes() {
    return READ_ONLY;
  }

  @Override
  public Map<String, Object> feedHead(String model, String route) {
    return Json.obj("aird", model, "model", model, "route", route, "op", ChangeRecorder.op(route));
  }

  @Override
  public Undo.Target undoTarget(String di) {
    ModelService.Session s = ModelService.session(di);
    return new Undo.Target() {
      @Override
      public Object undoTop() {
        return ModelService.undo(di);
      }

      @Override
      public EditingDomain domain() {
        return s.domain;
      }

      @Override
      public CommandStack stack() {
        return s.stack();
      }

      @Override
      public String toolName() {
        return "Papyrus";
      }
    };
  }

  @Override
  public void beginRequest() {
    try {
      StackGroups.begin();
    } catch (RuntimeException e) {
      PuppetApplication.log("stack groups: " + e);
    }
  }

  @Override
  public void endRequest(String[] tag) {
    try {
      StackGroups.end(tag == null ? null : tag[0]); // one request = one undo step
    } catch (RuntimeException e) {
      PuppetApplication.log("stack groups: " + e);
    }
  }

  @Override
  public void routes(Map<String, Server.Route> routes) {
    routes.put("/import", r -> Ui.call(() -> ModelService.importProject(r.req("path"))));
    routes.put("/sample", r -> Ui.call(() -> EditOps.sample(r.req("dir"), r.q.getOrDefault("name", "SysMLDemo"),
        !"false".equals(r.q.get("federation"))), 300_000));
    routes.put("/models", r -> Ui.call(ModelService::models));
    routes.put("/open", r -> Ui.call(() -> ModelService.open(r.model(), "true".equals(r.q.get("editor"))), 300_000));
    routes.put("/close", r -> Ui.call(() -> ModelService.close(r.model())));
    routes.put("/save", r -> Ui.call(() -> ModelService.save(r.model())));
    routes.put("/tree", r -> Ui.call(() -> ModelService.tree(r.model(), r.q.get("id"), Server.intParam(r.q, "offset", 0),
        Server.intParam(r.q, "limit", 200), r.q.get("external"))));
    routes.put("/resources", r -> Ui.call(() -> ResourceOps.resources(r.model())));
    routes.put("/object", r -> Ui.call(() -> PropertyOps.object(r.model(), r.req("id"))));
    routes.put("/search", r -> Ui.call(() -> SearchOps.search(r.model(), r.q.getOrDefault("q", ""), r.q.get("type"),
        Server.intParam(r.q, "limit", 25))));
    routes.put("/diagrams", r -> Ui.call(() -> ModelService.diagrams(r.model())));
    routes.put("/svg", r -> {
      byte[] svg = Ui.call(() -> RenderOps.svg(r.model(), r.req("uid")));
      return new Server.Raw("image/svg+xml", svg);
    });
    routes.put("/svgmap", r -> Ui.call(() -> RenderOps.svgmap(r.model(), r.req("uid"))));
    routes.put("/set", r -> {
      String body = r.body();
      return Ui.call(() -> PropertyOps.set(r.model(), body));
    });
    routes.put("/deleteElement", r -> Ui.call(() -> DiagramOps.deleteElement(r.model(), r.req("id"))));
    routes.put("/delete", r -> Ui.call(() -> DiagramOps.delete(r.model(), r.req("uid"), r.req("element"),
        !"false".equals(r.q.get("fromModel")))));
    routes.put("/move", r -> {
      String body = r.body();
      return Ui.call(() -> LayoutOps.apply(r.model(), r.req("uid"), body, "move"));
    });
    routes.put("/notation", r -> Ui.call(() -> LayoutOps.notation(r.model(), r.req("uid"))));
    // /layout, /route, /autoRoute: one body shape (LayoutOps.apply); /autoRoute joins the undo step before it
    for (String p : List.of("/layout", "/route", "/autoRoute")) {
      routes.put(p, r -> {
        String body = r.body();
        return Ui.call(() -> LayoutOps.apply(r.model(), r.req("uid"), body, p.substring(1)));
      });
    }
    routes.put("/undo", r -> Ui.call(() -> ModelService.undo(r.model())));
    routes.put("/stack", r -> Ui.call(() -> StackGroups.describe(ModelService.session(r.model()))));
    routes.put("/creatable", r -> Ui.call(() -> CreateOps.creatable(r.model(), r.req("id"))));
    routes.put("/create", r -> Ui.call(() -> CreateOps.createRoute(r.model(), r.req("parent"), r.req("type"), r.q.get("name"),
        r.q.get("role"))));
    routes.put("/diagramKinds", r -> Ui.call(() -> KindOps.kinds(r.model(), r.req("id"))));
    Server.Route createDiagram = r -> Ui.call(() -> EditOps.createDiagramRoute(r.model(), r.q.containsKey("id")
        ? r.req("id") : r.req("owner"), r.req("kind"), r.q.get("name")));
    routes.put("/createDiagram", createDiagram);
    routes.put("/diagram", createDiagram); // the spike's name
    MenuOps.routes(routes); // /menu, /menuRun: the model explorer's context menu
    // a state machine Transition's or State's texts with their references: GET reads, POST writes (StmTextOps)
    routes.put("/stmTexts", r -> {
      if ("POST".equalsIgnoreCase(r.exchange.getRequestMethod())) {
        String body = r.body();
        return Ui.call(() -> StmTextOps.post(r.model(), r.req("id"), body));
      }
      return Ui.call(() -> StmTextOps.get(r.model(), r.req("id")));
    });
    // sequence diagrams: show an Interaction's existing lifelines, fragments and messages where asked (SequenceOps)
    routes.put("/sequenceViews", r -> {
      String body = r.body();
      return Ui.call(() -> SequenceOps.views(r.model(), r.req("uid"), body));
    });
    // a diagram's SysML frame (DB InfraGO's EULYNX plugin's notation): GET reads, POST adds, changes or removes it
    routes.put("/diagramFrame", r -> {
      if ("POST".equalsIgnoreCase(r.exchange.getRequestMethod())) {
        String body = r.body();
        return Ui.call(() -> FrameOps.post(r.model(), r.req("uid"), body));
      }
      return Ui.call(() -> FrameOps.get(r.model(), r.req("uid")));
    });
    routes.put("/palette", r -> Ui.call(() -> PaletteOps.palette(r.model(), r.req("uid"))));
    routes.put("/tool", r -> Ui.call(() -> PaletteOps.apply(r.model(), r.req("uid"), r.req("tool"), r.q)));
    routes.put("/dropTargets", r -> r.q.get("id") == null
        // moving a view into another container is not supported (/drop refuses element=): nowhere to go
        ? Json.obj("element", r.req("element"), "targets", List.of(), "ms", 0)
        : Ui.call(() -> EditOps.dropTargetsRoute(r.model(), r.req("uid"), r.req("id"))));
    routes.put("/drop", r -> {
      if (r.q.get("element") != null && r.q.get("id") == null && r.q.get("elements") == null) {
        throw new IllegalArgumentException("moving a view into another container (element=) is not supported");
      }
      return Ui.call(() -> EditOps.dropRoute(r.model(), r.req("uid"),
          r.q.containsKey("target") ? r.q.get("target") : r.q.get("into"),
          r.q.containsKey("id") ? r.req("id") : r.req("elements"), Server.intParam(r.q, "x", 40), Server.intParam(r.q, "y", 40),
          r.q.get("classes")));
    });
  }
}
