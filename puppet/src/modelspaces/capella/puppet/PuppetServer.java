// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package modelspaces.capella.puppet;

import java.io.IOException;
import java.io.OutputStream;
import java.io.PrintWriter;
import java.io.StringWriter;
import java.net.InetSocketAddress;
import java.net.URLDecoder;
import java.nio.charset.StandardCharsets;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.concurrent.Executors;

import com.sun.net.httpserver.HttpExchange;
import com.sun.net.httpserver.HttpServer;

/**
 * HTTP/JSON surface of the puppet. Spike-grade: query parameters in, JSON or SVG out.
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
final class PuppetServer {

  private static HttpServer server;

  private PuppetServer() {
  }

  static synchronized void start(int port, long t0) throws IOException {
    if (server != null) {
      return;
    }
    server = HttpServer.create(new InetSocketAddress(port), 64);
    server.setExecutor(Executors.newFixedThreadPool(8));
    server.createContext("/", PuppetServer::handle);
    try {
      Ui.call(() -> {
        DiagramOps.installCallBack();
        return null;
      });
    } catch (Exception e) {
      throw new IOException(e);
    }
    server.start();
    PuppetApplication.log("listening on :" + port + " (startup " + (System.currentTimeMillis() - t0) + " ms)");
    ModelService.startupMillis = System.currentTimeMillis() - t0;
  }

  static synchronized void stop() {
    if (server != null) {
      server.stop(0);
      server = null;
    }
  }

  private static void handle(HttpExchange ex) throws IOException {
    long t = System.nanoTime();
    String path = ex.getRequestURI().getPath();
    Map<String, String> q = query(ex.getRequestURI().getRawQuery());
    Ui.TAG.set(new String[] { path, ex.getRequestHeaders().getFirst("X-Puppet-User"),
        ex.getRequestHeaders().getFirst("X-Puppet-Client") });
    try {
      Object result;
      switch (path) {
      case "/health":
        result = Json.obj("ok", true, "mode", PuppetApplication.mode);
        break;
      case "/capabilities":
        result = capabilities();
        break;
      case "/stats":
        result = ModelService.stats();
        break;
      case "/gc":
        System.gc();
        result = ModelService.stats();
        break;
      case "/shutdown":
        PuppetApplication.requestShutdown();
        result = Json.obj("ok", true);
        break;
      case "/import":
        result = Ui.call(() -> ModelService.importProject(req(q, "path")));
        break;
      case "/models":
        result = Ui.call(ModelService::models);
        break;
      case "/open":
        result = Ui.call(() -> ModelService.open(req(q, "aird")));
        break;
      case "/close":
        result = Ui.call(() -> ModelService.close(req(q, "aird")));
        break;
      case "/diagrams":
        result = Ui.call(() -> ModelService.diagrams(req(q, "aird")));
        break;
      case "/svg": {
        byte[] svg = Ui.call(() -> ModelService.svg(req(q, "aird"), req(q, "uid")));
        send(ex, 200, "image/svg+xml", svg, t);
        return;
      }
      case "/file": {
        Object[] tf = Ui.call(() -> ModelTree.file(req(q, "aird"), req(q, "path")));
        send(ex, 200, (String) tf[0], (byte[]) tf[1], t);
        return;
      }
      case "/icon": {
        byte[] png = Ui.call(() -> Icons.png(req(q, "key")));
        ex.getResponseHeaders().add("Cache-Control", "public, max-age=31536000, immutable");
        send(ex, 200, "image/png", png, t);
        return;
      }
      case "/elements":
        result = Ui.call(() -> DiagramOps.elements(req(q, "aird"), req(q, "uid")));
        break;
      case "/tools":
        result = Ui.call(() -> DiagramOps.tools(req(q, "aird"), req(q, "uid")));
        break;
      case "/tool":
        result = Ui.call(() -> DiagramOps.applyTool(req(q, "aird"), req(q, "uid"), req(q, "tool"), q));
        break;
      case "/delete":
        result = Ui.call(() -> DiagramOps.delete(req(q, "aird"), req(q, "uid"), req(q, "element"),
            !"false".equals(q.get("fromModel")), q));
        break;
      case "/sync":
        result = Ui.call(() -> DiagramOps.sync(req(q, "aird"), req(q, "uid")));
        break;
      case "/refresh":
        result = Ui.call(() -> DiagramOps.refresh(req(q, "aird"), req(q, "uid")));
        break;
      case "/flushUndo":
        result = Ui.call(() -> DiagramOps.flushUndo(req(q, "aird")));
        break;
      case "/stack":
        result = Ui.call(() -> DiagramOps.stack(req(q, "aird")));
        break;
      case "/importCompare":
        result = Ui.call(() -> ImportOps.compare(req(q, "aird"), req(q, "incoming"), req(q, "ancestor"),
            q.getOrDefault("branch", "incoming")), 300_000);
        break;
      case "/importMerge": {
        String body = new String(ex.getRequestBody().readAllBytes(), StandardCharsets.UTF_8);
        result = Ui.call(() -> {
          @SuppressWarnings("unchecked")
          Map<String, Object> in = (Map<String, Object>) Json.parse(body);
          java.util.List<Integer> idx = null;
          if (in.get("indices") instanceof java.util.List) {
            idx = new java.util.ArrayList<>();
            for (Object o : (java.util.List<?>) in.get("indices")) {
              idx.add(((Number) o).intValue());
            }
          }
          return ImportOps.merge(req(q, "aird"), (String) in.get("token"), idx);
        }, 300_000);
        break;
      }
      case "/undoMine": {
        String user = ex.getRequestHeaders().getFirst("X-Puppet-User");
        result = Ui.call(() -> UndoOps.undoMine(req(q, "aird"), user));
        break;
      }
      case "/undo":
        result = Ui.call(() -> DiagramOps.undo(req(q, "aird")));
        break;
      case "/tree":
        result = Ui.call(() -> Explorer.children(req(q, "aird"), q.get("id"),
            Integer.parseInt(q.getOrDefault("offset", "0")), Integer.parseInt(q.getOrDefault("limit", "200")),
            q.get("filters")));
        break;
      case "/changes": // long-poll on the HTTP thread; never touches the UI thread
        result = ChangeFeed.since(Long.parseLong(q.getOrDefault("since", "-1")),
            Long.parseLong(q.getOrDefault("timeoutMs", "25000")));
        break;
      case "/treeFilters":
        result = Ui.call(TreeFilters::list);
        break;
      case "/browse":
        result = Ui.call(() -> SemanticBrowser.browse(req(q, "aird"), req(q, "id")));
        break;
      case "/object":
        result = Ui.call(() -> ModelTree.object(req(q, "aird"), req(q, "id"), q.get("filters")));
        break;
      case "/search":
        result = Ui.call(() -> SearchOps.search(req(q, "aird"), q.getOrDefault("q", ""), q.get("type"),
            Integer.parseInt(q.getOrDefault("limit", "25"))));
        break;
      case "/menu":
        result = Ui.call(() -> MenuOps.list(req(q, "aird"), q.getOrDefault("where", "tree"), q.get("uid"),
            q.get("target")));
        break;
      case "/menuRun": {
        String body = new String(ex.getRequestBody().readAllBytes(), StandardCharsets.UTF_8);
        @SuppressWarnings("unchecked")
        Map<String, Object> in = (Map<String, Object>) Json.parse(body);
        @SuppressWarnings("unchecked")
        List<String> itemPath = (List<String>) in.get("path");
        result = Ui.call(() -> MenuOps.run(req(q, "aird"), q.getOrDefault("where", "tree"), q.get("uid"),
            q.get("target"), itemPath));
        break;
      }
      case "/resources":
        result = Ui.call(() -> ResourceOps.resources(req(q, "aird")));
        break;
      case "/deleteElement":
        result = Ui.call(() -> MenuOps.deleteElement(req(q, "aird"), req(q, "id")));
        break;
      case "/scenario":
        result = Ui.call(() -> ScenarioOps.outline(req(q, "aird"), req(q, "uid")));
        break;
      case "/svgmap":
        result = Ui.call(() -> LayoutOps.svgmap(req(q, "aird"), req(q, "uid")));
        break;
      case "/set": {
        String body = new String(ex.getRequestBody().readAllBytes(), StandardCharsets.UTF_8);
        result = Ui.call(() -> PropertyOps.set(req(q, "aird"), body));
        break;
      }
      case "/notation":
        result = Ui.call(() -> LayoutOps.notation(req(q, "aird"), req(q, "uid")));
        break;
      case "/layout": {
        String body = new String(ex.getRequestBody().readAllBytes(), StandardCharsets.UTF_8);
        result = Ui.call(() -> LayoutOps.apply(req(q, "aird"), req(q, "uid"), body));
        break;
      }
      case "/palette":
        result = Ui.call(() -> PaletteOps.palette(req(q, "aird"), req(q, "uid"), "true".equals(q.get("all"))));
        break;
      case "/toolTargets":
        result = Ui.call(() -> PaletteOps.targets(req(q, "aird"), req(q, "uid"), req(q, "tool"), q.get("source")));
        break;
      case "/move": {
        String body = new String(ex.getRequestBody().readAllBytes(), StandardCharsets.UTF_8);
        result = Ui.call(() -> PaletteOps.move(req(q, "aird"), req(q, "uid"), body));
        break;
      }
      case "/directEdit":
        result = Ui.call(() -> PaletteOps.directEdit(req(q, "aird"), req(q, "uid"), req(q, "element"), req(q, "text")));
        break;
      case "/diagramKinds":
        result = Ui.call(() -> PaletteOps.kinds(req(q, "aird"), req(q, "id")));
        break;
      case "/table":
        result = Ui.call(() -> TableOps.get(req(q, "aird"), req(q, "uid")));
        break;
      case "/tableCell":
        result = Ui.call(() -> TableOps.setCell(req(q, "aird"), req(q, "uid"), req(q, "line"), req(q, "column"),
            q.getOrDefault("value", "")));
        break;
      case "/filters":
        result = Ui.call(() -> FilterOps.list(req(q, "aird"), req(q, "uid")));
        break;
      case "/filter":
        result = Ui.call(() -> FilterOps.set(req(q, "aird"), req(q, "uid"), q.getOrDefault("kind", "filter"), req(q, "name"),
            "true".equals(q.get("on"))));
        break;
      case "/home":
        result = Ui.call(() -> HomeOps.home(req(q, "aird")));
        break;
      case "/createDiagram":
        // either a kind on an element, or a Capella home-screen activity (its default target, else candidates)
        result = Ui.call(() -> q.get("activity") != null
            ? HomeOps.create(req(q, "aird"), q.get("activity"), q.get("id"), q.get("name"))
            : PaletteOps.create(req(q, "aird"), req(q, "id"), req(q, "kind"), q.get("name")));
        break;
      case "/dropTargets":
        result = Ui.call(() -> DropOps.dropTargets(req(q, "aird"), req(q, "uid"), q.get("element"), q.get("id")));
        break;
      case "/drop":
        result = Ui.call(() -> DropOps.drop(req(q, "aird"), req(q, "uid"), q.get("element"), q.get("id"),
            q.getOrDefault("target", ""), q));
        break;
      case "/reconnectTargets":
        result = Ui.call(() -> DropOps.reconnectTargets(req(q, "aird"), req(q, "uid"), req(q, "edge"),
            "source".equals(req(q, "end"))));
        break;
      case "/reconnect":
        result = Ui.call(() -> DropOps.reconnect(req(q, "aird"), req(q, "uid"), req(q, "edge"),
            "source".equals(req(q, "end")), req(q, "to"), q));
        break;
      case "/pin":
        result = Ui.call(() -> DropOps.pin(req(q, "aird"), req(q, "uid"), List.of(req(q, "elements").split(",")),
            !"false".equals(q.get("pinned"))));
        break;
      case "/route":
      case "/autoRoute": {
        String body = new String(ex.getRequestBody().readAllBytes(), StandardCharsets.UTF_8);
        String label = path.equals("/route") ? "route edges" : "puppet: route";
        result = Ui.call(() -> LayoutOps.apply(req(q, "aird"), req(q, "uid"), body, label));
        break;
      }
      case "/noteText": {
        String body = new String(ex.getRequestBody().readAllBytes(), StandardCharsets.UTF_8);
        result = Ui.call(() -> NoteOps.setText(req(q, "aird"), req(q, "uid"), req(q, "view"),
            (String) ((Map<String, Object>) Json.parse(body)).get("text")));
        break;
      }
      case "/noteDelete":
        result = Ui.call(() -> NoteOps.delete(req(q, "aird"), req(q, "uid"), req(q, "view")));
        break;
      case "/noteMove":
        result = Ui.call(() -> NoteOps.move(req(q, "aird"), req(q, "uid"), req(q, "view"), Double.parseDouble(req(q, "x")),
            Double.parseDouble(req(q, "y")), q.get("w") == null ? null : Double.valueOf(q.get("w")),
            q.get("h") == null ? null : Double.valueOf(q.get("h")), "move note"));
        break;
      case "/noteCreate":
        result = Ui.call(() -> NoteOps.create(req(q, "aird"), req(q, "uid"), Double.parseDouble(req(q, "x")),
            Double.parseDouble(req(q, "y")), q.get("text")));
        break;
      case "/openEditor":
        result = Ui.call(() -> EditorOps.openEditor(req(q, "aird"), req(q, "uid"),
            Long.parseLong(q.getOrDefault("settleMs", "2000")), "true".equals(q.get("keep"))));
        break;
      case "/save":
        result = Ui.call(() -> DiagramOps.save(req(q, "aird")));
        break;
      default:
        send(ex, 404, "application/json", bytes(Json.write(Json.obj("error", "no route " + path))), t);
        return;
      }
      send(ex, 200, "application/json", bytes(Json.write(result)), t);
    } catch (Throwable e) {
      StringWriter sw = new StringWriter();
      e.printStackTrace(new PrintWriter(sw));
      PuppetApplication.log("error on " + path + ": " + e);
      if (e instanceof PropertyOps.Conflict) {
        send(ex, 409, "application/json", bytes(Json.write(Json.obj("error", "conflict", "conflict",
            ((PropertyOps.Conflict) e).data))), t);
        return;
      }
      if (e instanceof ResourceOps.ReadOnly) {
        send(ex, 403, "application/json", bytes(Json.write(Json.obj("error", e.getMessage(), "trace", sw.toString(),
            "interactions", Ui.drainEvents(), "readOnly", ((ResourceOps.ReadOnly) e).data))), t);
        return;
      }
      int code = e instanceof IllegalArgumentException ? 400 : e instanceof Ui.UiTimeoutException ? 504 : 500;
      send(ex, code, "application/json", bytes(Json.write(Json.obj("error", String.valueOf(e), "trace", sw.toString(),
          "interactions", Ui.drainEvents()))), t);
    }
  }

  /** What this puppet is and which optional parts of the HTTP contract it offers (docs/puppet-api.md §4). */
  private static Map<String, Object> capabilities() {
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

  private static String req(Map<String, String> q, String key) {
    String v = q.get(key);
    if (v == null || v.isEmpty()) {
      throw new IllegalArgumentException("missing parameter: " + key);
    }
    return v;
  }

  private static Map<String, String> query(String raw) {
    Map<String, String> m = new HashMap<>();
    if (raw == null) {
      return m;
    }
    for (String part : raw.split("&")) {
      int i = part.indexOf('=');
      String k = i < 0 ? part : part.substring(0, i);
      String v = i < 0 ? "" : part.substring(i + 1);
      m.put(URLDecoder.decode(k, StandardCharsets.UTF_8), URLDecoder.decode(v, StandardCharsets.UTF_8));
    }
    return m;
  }

  private static byte[] bytes(String s) {
    return s.getBytes(StandardCharsets.UTF_8);
  }

  private static void send(HttpExchange ex, int code, String type, byte[] body, long t) throws IOException {
    long[] ui = Ui.last.get();
    ex.getResponseHeaders().add("Content-Type", type);
    ex.getResponseHeaders().add("X-Puppet-Total-Ms", String.valueOf((System.nanoTime() - t) / 1_000_000));
    ex.getResponseHeaders().add("X-Puppet-Ui-Queue-Ms", String.valueOf(ui[0] / 1_000_000));
    ex.getResponseHeaders().add("X-Puppet-Ui-Work-Ms", String.valueOf(ui[1] / 1_000_000));
    ui[0] = 0;
    ui[1] = 0;
    ex.sendResponseHeaders(code, body.length);
    try (OutputStream os = ex.getResponseBody()) {
      os.write(body);
    }
  }
}
