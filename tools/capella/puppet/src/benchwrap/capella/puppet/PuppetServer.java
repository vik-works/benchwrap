// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package benchwrap.capella.puppet;

import java.io.IOException;
import java.util.List;
import java.util.Map;
import java.util.Set;

import org.eclipse.emf.common.command.CommandStack;
import org.eclipse.emf.edit.domain.EditingDomain;
import org.eclipse.sirius.business.api.session.Session;
import org.eclipse.swt.widgets.Shell;

import benchwrap.puppet.core.Json;
import benchwrap.puppet.core.Server;
import benchwrap.puppet.core.Tool;
import benchwrap.puppet.core.Ui;
import benchwrap.puppet.core.Undo;

/**
 * The Capella side of the puppet's HTTP/JSON surface ({@link Server} serves it, with the core routes): query
 * parameters in, JSON or SVG out.
 *
 * <pre>
 * GET  /health
 * GET  /stats
 * POST /gc
 * POST /shutdown
 * POST /import?path=/abs/project/dir           import an existing Capella project into the workspace (in place)
 * GET  /models                                  workspace .aird files + whether a session is open
 * POST /open?model=/Project/Model.aird          open a Sirius session (workspace path; alias: aird=, di=)
 * POST /close?model=...
 * GET  /diagrams?model=...                       representation descriptors
 * GET  /svg?model=...&uid=...                    render one diagram as SVG
 * GET  /elements?model=...&uid=...               diagram elements with GMF bounds (gmf=null => no notation view yet)
 * GET  /tools?model=...&uid=...                  palette tools of the diagram
 * POST /tool?model&uid&tool=NAME[&container|&source&target|&element][&name][&pick=id,id][&confirm][&sync=true]
 * POST /delete?model&uid&element[&fromModel=false][&confirm=false]
 * POST /sync?model&uid                           GMF canonical sync (what an open editor does)
 * POST /undo?model, POST /save?model
 * POST /link?model {relation, source, target, dryRun?}    involves | allocates | available_in (LinkOps)
 * POST /unlink?model {relation, source, target}
 * POST /connect?model {kind, source, target, name?, trigger?, dryRun?}   functional_exchange | component_exchange | transition
 * </pre>
 */
final class PuppetServer implements Tool {

  static final PuppetServer TOOL = new PuppetServer();

  /** Routes whose transactions are consequences (lazy refresh during a render), never published as changes. */
  private static final Set<String> READ_ONLY = Set.of("/palette", "/search", "/scenario", "/home", "/filters", "/table", "/toolTargets", "/dropTargets", "/reconnectTargets", "/diagramKinds", "/svg", "/svgmap", "/notation", "/elements", "/tree", "/object",
      "/browse", "/tools", "/diagrams", "/icon", "/file", "/stack", "/models", "/stats", "/openEditor",
      "/treeFilters", "/health", "/save", "/changes", "/probe");

  private PuppetServer() {
  }

  static synchronized void start(int port, long t0) throws IOException {
    if (Server.listening()) {
      return;
    }
    Server.use(TOOL);
    try {
      Ui.call(() -> {
        DiagramOps.installCallBack();
        return null;
      });
    } catch (Exception e) {
      throw new IOException(e);
    }
    Server.listen(port);
    PuppetApplication.log("listening on :" + port + " (startup " + (System.currentTimeMillis() - t0) + " ms)");
    ModelService.startupMillis = System.currentTimeMillis() - t0;
  }

  static synchronized void stop() {
    Server.stop();
  }

  @Override
  public Map<String, Object> health() {
    return Json.obj("ok", true, "mode", PuppetApplication.mode);
  }

  @Override
  public Object stats() {
    return ModelService.stats();
  }

  @Override
  public void shutdown() {
    PuppetApplication.requestShutdown();
  }

  /** The model handle (workspace path of the .aird): {@code model}, with {@code aird} and {@code di} as aliases. */
  @Override
  public String model(Map<String, String> q) {
    for (String k : List.of("model", "aird", "di")) {
      String v = q.get(k);
      if (v != null && !v.isEmpty()) {
        return v;
      }
    }
    throw new IllegalArgumentException("missing parameter: model (or aird, di)");
  }

  @Override
  public Set<String> readOnlyRoutes() {
    return READ_ONLY;
  }

  @Override
  public Map<String, Object> feedHead(String model, String route) {
    return Json.obj("aird", model, "route", route);
  }

  @Override
  public Undo.Target undoTarget(String aird) {
    Session s = ModelService.session(aird);
    return new Undo.Target() {
      @Override
      public Object undoTop() {
        return DiagramOps.undo(aird);
      }

      @Override
      public EditingDomain domain() {
        return s.getTransactionalEditingDomain();
      }

      @Override
      public CommandStack stack() {
        return s.getTransactionalEditingDomain().getCommandStack();
      }

      @Override
      public String toolName() {
        return "Capella";
      }

      @Override
      public void changed() {
        DiagramOps.changes++;
      }
    };
  }

  @Override
  public boolean handleDialog(Shell shell) {
    return CapellaDialogs.handle(shell);
  }

  @Override
  @SuppressWarnings("unchecked")
  public void routes(Map<String, Server.Route> routes) {
    routes.put("/import", r -> Ui.call(() -> ModelService.importProject(r.req("path"))));
    routes.put("/models", r -> Ui.call(ModelService::models));
    routes.put("/open", r -> Ui.call(() -> ModelService.open(r.model())));
    routes.put("/close", r -> Ui.call(() -> ModelService.close(r.model())));
    routes.put("/diagrams", r -> Ui.call(() -> ModelService.diagrams(r.model())));
    routes.put("/svg", r -> {
      byte[] svg = Ui.call(() -> ModelService.svg(r.model(), r.req("uid")));
      return new Server.Raw("image/svg+xml", svg);
    });
    routes.put("/file", r -> {
      Object[] tf = Ui.call(() -> ModelTree.file(r.model(), r.req("path")));
      return new Server.Raw((String) tf[0], (byte[]) tf[1]);
    });
    routes.put("/elements", r -> Ui.call(() -> DiagramOps.elements(r.model(), r.req("uid"))));
    routes.put("/tools", r -> Ui.call(() -> DiagramOps.tools(r.model(), r.req("uid"))));
    routes.put("/tool", r -> Ui.call(() -> DiagramOps.applyTool(r.model(), r.req("uid"), r.req("tool"), r.q)));
    routes.put("/delete", r -> Ui.call(() -> DiagramOps.delete(r.model(), r.req("uid"), r.req("element"),
        !"false".equals(r.q.get("fromModel")), r.q)));
    routes.put("/sync", r -> Ui.call(() -> DiagramOps.sync(r.model(), r.req("uid"))));
    routes.put("/refresh", r -> Ui.call(() -> DiagramOps.refresh(r.model(), r.req("uid"))));
    routes.put("/flushUndo", r -> Ui.call(() -> DiagramOps.flushUndo(r.model())));
    routes.put("/stack", r -> Ui.call(() -> DiagramOps.stack(r.model())));
    routes.put("/importCompare", r -> Ui.call(() -> ImportOps.compare(r.model(), r.req("incoming"), r.req("ancestor"),
        r.q.getOrDefault("branch", "incoming")), 300_000));
    routes.put("/importMerge", r -> {
      String body = r.body();
      return Ui.call(() -> {
        @SuppressWarnings("unchecked")
        Map<String, Object> in = (Map<String, Object>) Json.parse(body);
        java.util.List<Integer> idx = null;
        if (in.get("indices") instanceof java.util.List) {
          idx = new java.util.ArrayList<>();
          for (Object o : (java.util.List<?>) in.get("indices")) {
            idx.add(((Number) o).intValue());
          }
        }
        return ImportOps.merge(r.model(), (String) in.get("token"), idx);
      }, 300_000);
    });
    routes.put("/undo", r -> Ui.call(() -> DiagramOps.undo(r.model())));
    // undo of historian commits the change feed does not know (before a resume): {before, after, commits, subject,
    // expectSeq}
    routes.put("/undoCommit", r -> {
      String body = r.body();
      return Ui.call(() -> {
        Map<String, Object> in = (Map<String, Object>) Json.parse(body);
        List<String> commits = new java.util.ArrayList<>();
        for (Object o : (List<?>) in.getOrDefault("commits", List.of())) {
          commits.add(String.valueOf(o));
        }
        return RevertOps.revert(r.model(), (String) in.get("before"), (String) in.get("after"), commits,
            String.valueOf(in.getOrDefault("subject", "")),
            in.get("expectSeq") instanceof Number ? ((Number) in.get("expectSeq")).longValue() : -1L);
      }, 300_000);
    });
    routes.put("/tree", r -> Ui.call(() -> Explorer.children(r.model(), r.q.get("id"),
        Integer.parseInt(r.q.getOrDefault("offset", "0")), Integer.parseInt(r.q.getOrDefault("limit", "200")),
        r.q.get("filters"))));
    routes.put("/treeFilters", r -> Ui.call(TreeFilters::list));
    routes.put("/browse", r -> Ui.call(() -> SemanticBrowser.browse(r.model(), r.req("id"))));
    routes.put("/object", r -> Ui.call(() -> ModelTree.object(r.model(), r.req("id"), r.q.get("filters"))));
    routes.put("/search", r -> Ui.call(() -> SearchOps.search(r.model(), r.q.getOrDefault("q", ""), r.q.get("type"),
        Integer.parseInt(r.q.getOrDefault("limit", "25")))));
    routes.put("/menu", r -> Ui.call(() -> MenuOps.list(r.model(), r.q.getOrDefault("where", "tree"), r.q.get("uid"),
        r.q.get("target"))));
    routes.put("/menuRun", r -> {
      String body = r.body();
      @SuppressWarnings("unchecked")
      Map<String, Object> in = (Map<String, Object>) Json.parse(body);
      @SuppressWarnings("unchecked")
      List<String> itemPath = (List<String>) in.get("path");
      return Ui.call(() -> MenuOps.run(r.model(), r.q.getOrDefault("where", "tree"), r.q.get("uid"),
          r.q.get("target"), itemPath));
    });
    routes.put("/resources", r -> Ui.call(() -> ResourceOps.resources(r.model())));
    routes.put("/deleteElement", r -> Ui.call(() -> MenuOps.deleteElement(r.model(), r.req("id"))));
    routes.put("/scenario", r -> Ui.call(() -> ScenarioOps.outline(r.model(), r.req("uid"))));
    routes.put("/svgmap", r -> Ui.call(() -> LayoutOps.svgmap(r.model(), r.req("uid"))));
    routes.put("/set", r -> {
      String body = r.body();
      return Ui.call(() -> PropertyOps.set(r.model(), body));
    });
    routes.put("/link", r -> {
      String body = r.body();
      return Ui.call(() -> LinkOps.link(r.model(), body, false));
    });
    routes.put("/unlink", r -> {
      String body = r.body();
      return Ui.call(() -> LinkOps.link(r.model(), body, true));
    });
    routes.put("/connect", r -> {
      String body = r.body();
      return Ui.call(() -> LinkOps.connect(r.model(), body));
    });
    routes.put("/scenarioCondition", r -> {
      String body = r.body();
      return Ui.call(() -> ScenarioOps.condition(r.model(), body));
    });
    routes.put("/notation", r -> Ui.call(() -> LayoutOps.notation(r.model(), r.req("uid"))));
    routes.put("/layout", r -> {
      String body = r.body();
      return Ui.call(() -> LayoutOps.apply(r.model(), r.req("uid"), body));
    });
    routes.put("/palette", r -> Ui.call(() -> PaletteOps.palette(r.model(), r.req("uid"), "true".equals(r.q.get("all")))));
    routes.put("/toolTargets", r -> Ui.call(() -> PaletteOps.targets(r.model(), r.req("uid"), r.req("tool"), r.q.get("source"))));
    routes.put("/move", r -> {
      String body = r.body();
      return Ui.call(() -> PaletteOps.move(r.model(), r.req("uid"), body));
    });
    routes.put("/directEdit", r -> Ui.call(() -> PaletteOps.directEdit(r.model(), r.req("uid"), r.req("element"), r.req("text"))));
    routes.put("/diagramKinds", r -> Ui.call(() -> PaletteOps.kinds(r.model(), r.req("id"))));
    routes.put("/table", r -> Ui.call(() -> TableOps.get(r.model(), r.req("uid"))));
    routes.put("/tableCell", r -> Ui.call(() -> TableOps.setCell(r.model(), r.req("uid"), r.req("line"), r.req("column"),
        r.q.getOrDefault("value", ""))));
    routes.put("/filters", r -> Ui.call(() -> FilterOps.list(r.model(), r.req("uid"))));
    routes.put("/filter", r -> Ui.call(() -> FilterOps.set(r.model(), r.req("uid"), r.q.getOrDefault("kind", "filter"), r.req("name"),
        "true".equals(r.q.get("on")))));
    routes.put("/home", r -> Ui.call(() -> HomeOps.home(r.model())));
    routes.put("/createDiagram", r -> {
      // either a kind on an element, or a Capella home-screen activity (its default target, else candidates)
      return Ui.call(() -> r.q.get("activity") != null
          ? HomeOps.create(r.model(), r.q.get("activity"), r.q.get("id"), r.q.get("name"))
          : PaletteOps.create(r.model(), r.req("id"), r.req("kind"), r.q.get("name")));
    });
    routes.put("/dropTargets", r -> Ui.call(() -> DropOps.dropTargets(r.model(), r.req("uid"), r.q.get("element"), r.q.get("id"))));
    routes.put("/drop", r -> Ui.call(() -> DropOps.drop(r.model(), r.req("uid"), r.q.get("element"), r.q.get("id"),
        r.q.getOrDefault("target", ""), r.q)));
    routes.put("/reconnectTargets", r -> Ui.call(() -> DropOps.reconnectTargets(r.model(), r.req("uid"), r.req("edge"),
        "source".equals(r.req("end")))));
    routes.put("/reconnect", r -> Ui.call(() -> DropOps.reconnect(r.model(), r.req("uid"), r.req("edge"),
        "source".equals(r.req("end")), r.req("to"), r.q)));
    routes.put("/pin", r -> Ui.call(() -> DropOps.pin(r.model(), r.req("uid"), List.of(r.req("elements").split(",")),
        !"false".equals(r.q.get("pinned")))));
    Server.Route route = r -> {
      String body = r.body();
      String label = r.path.equals("/route") ? "route edges" : "puppet: route";
      return Ui.call(() -> LayoutOps.apply(r.model(), r.req("uid"), body, label));
    };
    routes.put("/route", route);
    routes.put("/autoRoute", route);
    routes.put("/noteText", r -> {
      String body = r.body();
      return Ui.call(() -> NoteOps.setText(r.model(), r.req("uid"), r.req("view"),
          (String) ((Map<String, Object>) Json.parse(body)).get("text")));
    });
    routes.put("/noteDelete", r -> Ui.call(() -> NoteOps.delete(r.model(), r.req("uid"), r.req("view"))));
    routes.put("/noteMove", r -> Ui.call(() -> NoteOps.move(r.model(), r.req("uid"), r.req("view"), Double.parseDouble(r.req("x")),
        Double.parseDouble(r.req("y")), r.q.get("w") == null ? null : Double.valueOf(r.q.get("w")),
        r.q.get("h") == null ? null : Double.valueOf(r.q.get("h")), "move note")));
    routes.put("/noteCreate", r -> Ui.call(() -> NoteOps.create(r.model(), r.req("uid"), Double.parseDouble(r.req("x")),
        Double.parseDouble(r.req("y")), r.q.get("text"))));
    routes.put("/openEditor", r -> Ui.call(() -> EditorOps.openEditor(r.model(), r.req("uid"),
        Long.parseLong(r.q.getOrDefault("settleMs", "2000")), "true".equals(r.q.get("keep")))));
    routes.put("/save", r -> Ui.call(() -> DiagramOps.save(r.model())));
  }

  /** What this puppet is and which optional parts of the HTTP contract it offers (core/docs/puppet-api.md §4). */
  @Override
  public Map<String, Object> capabilities() {
    String version = "7.0.1";
    org.osgi.framework.Bundle b = org.eclipse.core.runtime.Platform.getBundle("org.polarsys.capella.core.data.gen");
    if (b != null) {
      org.osgi.framework.Version v = b.getVersion();
      version = v.getMajor() + "." + v.getMinor() + "." + v.getMicro();
    }
    return Json.obj("tool", "capella", "toolName", "Capella", "toolVersion", version, "modelHandle", "aird",
        "modelFiles", List.of(".aird"),
        "features", List.of("tree", "object", "search", "diagrams", "svg", "set", "undo", "changes", "move", "delete",
            "palette", "layout", "notes", "home", "scenario", "tables", "browse", "menus", "import", "treeFilters",
            "filters", "createDiagram", "drop", "reconnect", "pin", "file", "directEdit", "resources", "link",
            "connect", "scenarioCondition", "undoGroup", "undoCommit"),
        "diagramKinds", Json.obj("sequence", List.of("Scenario", "Sequence")),
        "labelTypes", Json.obj("edgeName", "6001"));
  }
}
