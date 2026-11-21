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
import java.util.Map;
import java.util.concurrent.Executors;

import com.sun.net.httpserver.HttpExchange;
import com.sun.net.httpserver.HttpServer;

/**
 * HTTP/JSON surface of the Papyrus puppet. Spike-grade: query parameters in, JSON or SVG out.
 *
 * <pre>
 * GET  /health
 * GET  /stats
 * POST /shutdown
 * POST /import?path=/abs/project/dir                import an existing project into the workspace (in place)
 * POST /sample?dir=/models/SysMLDemo[&amp;name=SysMLDemo]  create (or open) the SysML 1.6 sample model there
 * GET  /models                                       workspace .di files, open or not
 * POST /open?di=/Project/model.di[&amp;editor=true]      open: headless ServicesRegistry, or the Papyrus editor
 * POST /close?di=...
 * GET  /tree?di=...[&amp;id=]                            children of id (no id: the root)
 * GET  /diagrams?di=...                              GMF (notation) diagrams
 * GET  /svg?di=...&amp;uid=...                           one diagram as SVG
 * GET  /svgmap?di=...&amp;uid=...                        its views with boxes/polylines in SVG coordinates
 * POST /set?di&amp;id&amp;value[&amp;feature=name][&amp;save=true]    set an attribute through Papyrus' edit service
 * POST /create?di&amp;parent&amp;type=ELEMENT_TYPE_ID[&amp;name]   create an element through a Papyrus element type
 * POST /diagram?di&amp;owner&amp;kind=REPRESENTATION_KIND[&amp;name]  create a diagram (architecture framework)
 * POST /drop?di&amp;uid&amp;elements=id,id[&amp;into=viewUid][&amp;x&amp;y]  show elements on a diagram (model explorer drop)
 * POST /undo?di, POST /save?di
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
        result = Json.obj("ok", true, "product", "papyrus");
        break;
      case "/stats":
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
        result = Ui.call(() -> EditOps.sample(req(q, "dir"), q.getOrDefault("name", "SysMLDemo")), 300_000);
        break;
      case "/models":
        result = Ui.call(ModelService::models);
        break;
      case "/open":
        result = Ui.call(() -> ModelService.open(req(q, "di"), "true".equals(q.get("editor"))), 300_000);
        break;
      case "/close":
        result = Ui.call(() -> ModelService.close(req(q, "di")));
        break;
      case "/tree":
        result = Ui.call(() -> ModelService.tree(req(q, "di"), q.get("id")));
        break;
      case "/diagrams":
        result = Ui.call(() -> ModelService.diagrams(req(q, "di")));
        break;
      case "/svg": {
        byte[] svg = Ui.call(() -> RenderOps.svg(req(q, "di"), req(q, "uid")));
        send(ex, 200, "image/svg+xml", svg, t);
        return;
      }
      case "/svgmap":
        result = Ui.call(() -> RenderOps.svgmap(req(q, "di"), req(q, "uid")));
        break;
      case "/set":
        result = Ui.call(() -> {
          Object r = ModelService.set(req(q, "di"), req(q, "id"), q.getOrDefault("feature", "name"), req(q, "value"));
          if ("true".equals(q.get("save"))) {
            ModelService.save(req(q, "di"));
          }
          return r;
        });
        break;
      case "/create":
        result = Ui.call(() -> EditOps.createRoute(req(q, "di"), req(q, "parent"), req(q, "type"), q.get("name")));
        break;
      case "/diagram":
        result = Ui.call(() -> EditOps.createDiagramRoute(req(q, "di"), req(q, "owner"), req(q, "kind"), q.get("name")));
        break;
      case "/drop":
        result = Ui.call(() -> EditOps.dropRoute(req(q, "di"), req(q, "uid"), q.get("into"), req(q, "elements"),
            Integer.parseInt(q.getOrDefault("x", "40")), Integer.parseInt(q.getOrDefault("y", "40"))));
        break;
      case "/undo":
        result = Ui.call(() -> ModelService.undo(req(q, "di")));
        break;
      case "/save":
        result = Ui.call(() -> ModelService.save(req(q, "di")));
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
