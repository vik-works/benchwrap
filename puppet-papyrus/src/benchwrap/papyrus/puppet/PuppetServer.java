// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package benchwrap.papyrus.puppet;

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
 * HTTP/JSON surface of the Papyrus puppet, following the Capella puppet's contract (docs/puppet-api.md). Dispatch by
 * path only; every model route runs serialized on the UI thread ({@link Ui#call}), and one request is one change-feed
 * entry. The model handle parameter is {@code model}, with {@code di} and {@code aird} as aliases. See
 * puppet-papyrus/README.md for the route list and the deviations.
 */
final class PuppetServer {

  static final String TOOL_VERSION = "7.1.0";
  /** What actually works here (the /capabilities contract agreed with the app). */
  static final List<String> FEATURES = List.of("tree", "object", "search", "diagrams", "svg", "set", "undo", "changes",
      "move", "delete", "creatable", "createDiagram", "drop", "palette", "resources");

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
    server.start();
    ModelService.startupMillis = System.currentTimeMillis() - t0;
    PuppetApplication.log("listening on :" + port + " (startup " + ModelService.startupMillis + " ms)");
  }

  static synchronized void stop() {
    if (server != null) {
      server.stop(0);
      server = null;
    }
  }

  /** The model handle: {@code model}, {@code di} or {@code aird} (a sibling .aird path maps to its .di). */
  static String model(Map<String, String> q) {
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

  private static String header(HttpExchange ex, String... names) {
    for (String n : names) {
      String v = ex.getRequestHeaders().getFirst(n);
      if (v != null) {
        return v;
      }
    }
    return null;
  }

  private static String body(HttpExchange ex) throws IOException {
    return new String(ex.getRequestBody().readAllBytes(), StandardCharsets.UTF_8);
  }

  private static int intParam(Map<String, String> q, String key, int dflt) {
    String v = q.get(key);
    return v == null || v.isEmpty() ? dflt : (int) Math.round(Double.parseDouble(v));
  }

  private static void handle(HttpExchange ex) throws IOException {
    long t = System.nanoTime();
    String path = ex.getRequestURI().getPath();
    Map<String, String> q = query(ex.getRequestURI().getRawQuery());
    // attribution, opaque: the backend forwards X-Puppet-User/-Client; X-User/X-Client-Id are accepted too
    String user = header(ex, "X-Puppet-User", "X-User");
    String client = header(ex, "X-Puppet-Client", "X-Client-Id");
    Ui.TAG.set(new String[] { path, user, client });
    try {
      Object result;
      switch (path) {
      case "/health":
        result = Json.obj("ok", true, "mode", "headless", "product", "papyrus");
        break;
      case "/capabilities":
        result = Json.obj("tool", "papyrus", "toolName", "Papyrus SysML", "toolVersion", TOOL_VERSION, "modelHandle",
            "di", "modelFiles", List.of(".di"), "features", FEATURES);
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
      case "/sample":
        result = Ui.call(() -> EditOps.sample(req(q, "dir"), q.getOrDefault("name", "SysMLDemo"),
            !"false".equals(q.get("federation"))), 300_000);
        break;
      case "/models":
        result = Ui.call(ModelService::models);
        break;
      case "/open":
        result = Ui.call(() -> ModelService.open(model(q), "true".equals(q.get("editor"))), 300_000);
        break;
      case "/close":
        result = Ui.call(() -> ModelService.close(model(q)));
        break;
      case "/save":
        result = Ui.call(() -> ModelService.save(model(q)));
        break;
      case "/tree":
        result = Ui.call(() -> ModelService.tree(model(q), q.get("id"), intParam(q, "offset", 0),
            intParam(q, "limit", 200), q.get("external")));
        break;
      case "/resources":
        result = Ui.call(() -> ResourceOps.resources(model(q)));
        break;
      case "/object":
        result = Ui.call(() -> PropertyOps.object(model(q), req(q, "id")));
        break;
      case "/search":
        result = Ui.call(() -> SearchOps.search(model(q), q.getOrDefault("q", ""), q.get("type"),
            intParam(q, "limit", 25)));
        break;
      case "/icon": {
        byte[] png = Ui.call(() -> Icons.png(req(q, "key")));
        ex.getResponseHeaders().add("Cache-Control", "public, max-age=31536000, immutable");
        send(ex, 200, "image/png", png, t);
        return;
      }
      case "/diagrams":
        result = Ui.call(() -> ModelService.diagrams(model(q)));
        break;
      case "/svg": {
        byte[] svg = Ui.call(() -> RenderOps.svg(model(q), req(q, "uid")));
        send(ex, 200, "image/svg+xml", svg, t);
        return;
      }
      case "/svgmap":
        result = Ui.call(() -> RenderOps.svgmap(model(q), req(q, "uid")));
        break;
      case "/set": {
        String body = body(ex);
        result = Ui.call(() -> PropertyOps.set(model(q), body));
        break;
      }
      case "/deleteElement":
        result = Ui.call(() -> DiagramOps.deleteElement(model(q), req(q, "id")));
        break;
      case "/delete":
        result = Ui.call(() -> DiagramOps.delete(model(q), req(q, "uid"), req(q, "element"),
            !"false".equals(q.get("fromModel"))));
        break;
      case "/move": {
        String body = body(ex);
        result = Ui.call(() -> DiagramOps.move(model(q), req(q, "uid"), body));
        break;
      }
      case "/undo":
        result = Ui.call(() -> ModelService.undo(model(q)));
        break;
      case "/undoMine":
        result = Ui.call(() -> UndoOps.undoMine(model(q), user));
        break;
      case "/stack":
        result = Ui.call(() -> StackGroups.describe(ModelService.session(model(q))));
        break;
      case "/changes": // long poll on the HTTP thread; never touches the UI thread
        result = ChangeFeed.since(Long.parseLong(q.getOrDefault("since", "-1")),
            Long.parseLong(q.getOrDefault("timeoutMs", "25000")));
        break;
      case "/creatable":
        result = Ui.call(() -> CreateOps.creatable(model(q), req(q, "id")));
        break;
      case "/create":
        result = Ui.call(() -> CreateOps.createRoute(model(q), req(q, "parent"), req(q, "type"), q.get("name"),
            q.get("role")));
        break;
      case "/diagramKinds":
        result = Ui.call(() -> KindOps.kinds(model(q), req(q, "id")));
        break;
      case "/createDiagram":
      case "/diagram": // the spike's name
        result = Ui.call(() -> EditOps.createDiagramRoute(model(q), q.containsKey("id") ? req(q, "id")
            : req(q, "owner"), req(q, "kind"), q.get("name")));
        break;
      case "/palette":
        result = Ui.call(() -> PaletteOps.palette(model(q), req(q, "uid")));
        break;
      case "/tool":
        result = Ui.call(() -> PaletteOps.apply(model(q), req(q, "uid"), req(q, "tool"), q));
        break;
      case "/drop":
        if (q.get("element") != null && q.get("id") == null && q.get("elements") == null) {
          throw new IllegalArgumentException("moving a view into another container (element=) is not supported");
        }
        result = Ui.call(() -> EditOps.dropRoute(model(q), req(q, "uid"),
            q.containsKey("target") ? q.get("target") : q.get("into"),
            q.containsKey("id") ? req(q, "id") : req(q, "elements"), intParam(q, "x", 40), intParam(q, "y", 40)));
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
      if (e instanceof ResourceOps.ReadOnly) {
        send(ex, 403, "application/json", bytes(Json.write(Json.obj("error", e.getMessage(), "readOnly",
            ((ResourceOps.ReadOnly) e).data, "trace", sw.toString(), "interactions", Ui.drainEvents()))), t);
        return;
      }
      if (e instanceof PropertyOps.Conflict) {
        send(ex, 409, "application/json", bytes(Json.write(Json.obj("error", "conflict", "conflict",
            ((PropertyOps.Conflict) e).data))), t);
        return;
      }
      int code = e instanceof IllegalArgumentException ? 400 : e instanceof Ui.UiTimeoutException ? 504 : 500;
      send(ex, code, "application/json", bytes(Json.write(Json.obj("error", String.valueOf(e), "trace", sw.toString(),
          "interactions", Ui.drainEvents()))), t);
    }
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
