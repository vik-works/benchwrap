// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package modelspaces.capella.puppet;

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
 * POST /open?aird=/Project/Model.aird           open a Sirius session (workspace path)
 * POST /close?aird=...
 * GET  /diagrams?aird=...                       representation descriptors
 * GET  /svg?aird=...&uid=...                    render one diagram as SVG
 * GET  /elements?aird=...&uid=...               diagram elements with GMF bounds (gmf=null => no notation view yet)
 * GET  /tools?aird=...&uid=...                  palette tools of the diagram
 * POST /tool?aird&uid&tool=NAME[&container|&source&target|&element][&name][&pick=id,id][&confirm][&sync=true]
 * POST /delete?aird&uid&element[&fromModel=false][&confirm=false]
 * POST /sync?aird&uid                           GMF canonical sync (what an open editor does)
 * POST /undo?aird, POST /save?aird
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

  @Override
  public String model(Map<String, String> q) {
    return Server.req(q, "aird");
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
    routes.put("/open", r -> Ui.call(() -> ModelService.open(r.req("aird"))));
    routes.put("/close", r -> Ui.call(() -> ModelService.close(r.req("aird"))));
    routes.put("/diagrams", r -> Ui.call(() -> ModelService.diagrams(r.req("aird"))));
    routes.put("/svg", r -> {
      byte[] svg = Ui.call(() -> ModelService.svg(r.req("aird"), r.req("uid")));
      return new Server.Raw("image/svg+xml", svg);
    });
    routes.put("/file", r -> {
      Object[] tf = Ui.call(() -> ModelTree.file(r.req("aird"), r.req("path")));
      return new Server.Raw((String) tf[0], (byte[]) tf[1]);
    });
    routes.put("/elements", r -> Ui.call(() -> DiagramOps.elements(r.req("aird"), r.req("uid"))));
    routes.put("/tools", r -> Ui.call(() -> DiagramOps.tools(r.req("aird"), r.req("uid"))));
    routes.put("/tool", r -> Ui.call(() -> DiagramOps.applyTool(r.req("aird"), r.req("uid"), r.req("tool"), r.q)));
    routes.put("/delete", r -> Ui.call(() -> DiagramOps.delete(r.req("aird"), r.req("uid"), r.req("element"),
        !"false".equals(r.q.get("fromModel")), r.q)));
    routes.put("/sync", r -> Ui.call(() -> DiagramOps.sync(r.req("aird"), r.req("uid"))));
    routes.put("/refresh", r -> Ui.call(() -> DiagramOps.refresh(r.req("aird"), r.req("uid"))));
    routes.put("/flushUndo", r -> Ui.call(() -> DiagramOps.flushUndo(r.req("aird"))));
    routes.put("/stack", r -> Ui.call(() -> DiagramOps.stack(r.req("aird"))));
    routes.put("/importCompare", r -> Ui.call(() -> ImportOps.compare(r.req("aird"), r.req("incoming"), r.req("ancestor"),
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
        return ImportOps.merge(r.req("aird"), (String) in.get("token"), idx);
      }, 300_000);
    });
    routes.put("/undo", r -> Ui.call(() -> DiagramOps.undo(r.req("aird"))));
    routes.put("/tree", r -> Ui.call(() -> Explorer.children(r.req("aird"), r.q.get("id"),
        Integer.parseInt(r.q.getOrDefault("offset", "0")), Integer.parseInt(r.q.getOrDefault("limit", "200")),
        r.q.get("filters"))));
    routes.put("/treeFilters", r -> Ui.call(TreeFilters::list));
    routes.put("/browse", r -> Ui.call(() -> SemanticBrowser.browse(r.req("aird"), r.req("id"))));
    routes.put("/object", r -> Ui.call(() -> ModelTree.object(r.req("aird"), r.req("id"), r.q.get("filters"))));
    routes.put("/search", r -> Ui.call(() -> SearchOps.search(r.req("aird"), r.q.getOrDefault("q", ""), r.q.get("type"),
        Integer.parseInt(r.q.getOrDefault("limit", "25")))));
    routes.put("/menu", r -> Ui.call(() -> MenuOps.list(r.req("aird"), r.q.getOrDefault("where", "tree"), r.q.get("uid"),
        r.q.get("target"))));
    routes.put("/menuRun", r -> {
      String body = r.body();
      @SuppressWarnings("unchecked")
      Map<String, Object> in = (Map<String, Object>) Json.parse(body);
      @SuppressWarnings("unchecked")
      List<String> itemPath = (List<String>) in.get("path");
      return Ui.call(() -> MenuOps.run(r.req("aird"), r.q.getOrDefault("where", "tree"), r.q.get("uid"),
          r.q.get("target"), itemPath));
    });
    routes.put("/resources", r -> Ui.call(() -> ResourceOps.resources(r.req("aird"))));
    routes.put("/deleteElement", r -> Ui.call(() -> MenuOps.deleteElement(r.req("aird"), r.req("id"))));
    routes.put("/scenario", r -> Ui.call(() -> ScenarioOps.outline(r.req("aird"), r.req("uid"))));
    routes.put("/svgmap", r -> Ui.call(() -> LayoutOps.svgmap(r.req("aird"), r.req("uid"))));
    routes.put("/set", r -> {
      String body = r.body();
      return Ui.call(() -> PropertyOps.set(r.req("aird"), body));
    });
    routes.put("/notation", r -> Ui.call(() -> LayoutOps.notation(r.req("aird"), r.req("uid"))));
    routes.put("/layout", r -> {
      String body = r.body();
      return Ui.call(() -> LayoutOps.apply(r.req("aird"), r.req("uid"), body));
    });
    routes.put("/palette", r -> Ui.call(() -> PaletteOps.palette(r.req("aird"), r.req("uid"), "true".equals(r.q.get("all")))));
    routes.put("/toolTargets", r -> Ui.call(() -> PaletteOps.targets(r.req("aird"), r.req("uid"), r.req("tool"), r.q.get("source"))));
    routes.put("/move", r -> {
      String body = r.body();
      return Ui.call(() -> PaletteOps.move(r.req("aird"), r.req("uid"), body));
    });
    routes.put("/directEdit", r -> Ui.call(() -> PaletteOps.directEdit(r.req("aird"), r.req("uid"), r.req("element"), r.req("text"))));
    routes.put("/diagramKinds", r -> Ui.call(() -> PaletteOps.kinds(r.req("aird"), r.req("id"))));
    routes.put("/table", r -> Ui.call(() -> TableOps.get(r.req("aird"), r.req("uid"))));
    routes.put("/tableCell", r -> Ui.call(() -> TableOps.setCell(r.req("aird"), r.req("uid"), r.req("line"), r.req("column"),
        r.q.getOrDefault("value", ""))));
    routes.put("/filters", r -> Ui.call(() -> FilterOps.list(r.req("aird"), r.req("uid"))));
    routes.put("/filter", r -> Ui.call(() -> FilterOps.set(r.req("aird"), r.req("uid"), r.q.getOrDefault("kind", "filter"), r.req("name"),
        "true".equals(r.q.get("on")))));
    routes.put("/home", r -> Ui.call(() -> HomeOps.home(r.req("aird"))));
    routes.put("/createDiagram", r -> {
      // either a kind on an element, or a Capella home-screen activity (its default target, else candidates)
      return Ui.call(() -> r.q.get("activity") != null
          ? HomeOps.create(r.req("aird"), r.q.get("activity"), r.q.get("id"), r.q.get("name"))
          : PaletteOps.create(r.req("aird"), r.req("id"), r.req("kind"), r.q.get("name")));
    });
    routes.put("/dropTargets", r -> Ui.call(() -> DropOps.dropTargets(r.req("aird"), r.req("uid"), r.q.get("element"), r.q.get("id"))));
    routes.put("/drop", r -> Ui.call(() -> DropOps.drop(r.req("aird"), r.req("uid"), r.q.get("element"), r.q.get("id"),
        r.q.getOrDefault("target", ""), r.q)));
    routes.put("/reconnectTargets", r -> Ui.call(() -> DropOps.reconnectTargets(r.req("aird"), r.req("uid"), r.req("edge"),
        "source".equals(r.req("end")))));
    routes.put("/reconnect", r -> Ui.call(() -> DropOps.reconnect(r.req("aird"), r.req("uid"), r.req("edge"),
        "source".equals(r.req("end")), r.req("to"), r.q)));
    routes.put("/pin", r -> Ui.call(() -> DropOps.pin(r.req("aird"), r.req("uid"), List.of(r.req("elements").split(",")),
        !"false".equals(r.q.get("pinned")))));
    Server.Route route = r -> {
      String body = r.body();
      String label = r.path.equals("/route") ? "route edges" : "puppet: route";
      return Ui.call(() -> LayoutOps.apply(r.req("aird"), r.req("uid"), body, label));
    };
    routes.put("/route", route);
    routes.put("/autoRoute", route);
    routes.put("/noteText", r -> {
      String body = r.body();
      return Ui.call(() -> NoteOps.setText(r.req("aird"), r.req("uid"), r.req("view"),
          (String) ((Map<String, Object>) Json.parse(body)).get("text")));
    });
    routes.put("/noteDelete", r -> Ui.call(() -> NoteOps.delete(r.req("aird"), r.req("uid"), r.req("view"))));
    routes.put("/noteMove", r -> Ui.call(() -> NoteOps.move(r.req("aird"), r.req("uid"), r.req("view"), Double.parseDouble(r.req("x")),
        Double.parseDouble(r.req("y")), r.q.get("w") == null ? null : Double.valueOf(r.q.get("w")),
        r.q.get("h") == null ? null : Double.valueOf(r.q.get("h")), "move note")));
    routes.put("/noteCreate", r -> Ui.call(() -> NoteOps.create(r.req("aird"), r.req("uid"), Double.parseDouble(r.req("x")),
        Double.parseDouble(r.req("y")), r.q.get("text"))));
    routes.put("/openEditor", r -> Ui.call(() -> EditorOps.openEditor(r.req("aird"), r.req("uid"),
        Long.parseLong(r.q.getOrDefault("settleMs", "2000")), "true".equals(r.q.get("keep")))));
    routes.put("/save", r -> Ui.call(() -> DiagramOps.save(r.req("aird"))));
  }

  /** What this puppet is and which optional parts of the HTTP contract it offers (docs/puppet-api.md §4). */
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
            "filters", "createDiagram", "drop", "reconnect", "pin", "file", "directEdit", "resources"),
        "diagramKinds", Json.obj("sequence", List.of("Scenario", "Sequence")),
        "labelTypes", Json.obj("edgeName", "6001"));
  }
}
