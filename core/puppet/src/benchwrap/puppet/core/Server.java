// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package benchwrap.puppet.core;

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
 * HTTP/JSON surface of a puppet (core/docs/puppet-api.md): query parameters in, JSON (or SVG, PNG, files) out; dispatch by
 * path only. The core routes are the tool-independent ones ({@code /health /capabilities /stats /gc /shutdown
 * /changes /icon /undoMine}); the {@link Tool} adds its own. Every response carries the timing headers
 * ({@code X-Puppet-Total-Ms}, {@code X-Puppet-Ui-Queue-Ms}, {@code X-Puppet-Ui-Work-Ms}); errors are
 * {@code {"error", "trace", "interactions"}} with 400 (bad request), 504 (UI thread stuck) or 500, or an
 * {@link HttpError}'s own status and body.
 */
public final class Server {

  /** One route: a JSON-able result, or {@link Raw} for anything else. */
  @FunctionalInterface
  public interface Route {
    Object handle(Request r) throws Exception;
  }

  /** A request as routes see it. */
  public static final class Request {
    public final HttpExchange exchange;
    public final String path;
    public final Map<String, String> q;
    /** attribution, opaque (from {@link Tool#userHeaders} / {@link Tool#clientHeaders}) */
    public final String user;
    public final String client;

    Request(HttpExchange exchange, String path, Map<String, String> q, String user, String client) {
      this.exchange = exchange;
      this.path = path;
      this.q = q;
      this.user = user;
      this.client = client;
    }

    /** A required parameter. */
    public String req(String key) {
      return Server.req(q, key);
    }

    /** The model handle ({@link Tool#model}). */
    public String model() {
      return tool.model(q);
    }

    /** The request body as UTF-8 text. */
    public String body() throws IOException {
      return new String(exchange.getRequestBody().readAllBytes(), StandardCharsets.UTF_8);
    }
  }

  /** A non-JSON 200 response. */
  public static final class Raw {
    final String type;
    final byte[] body;
    final String[] headers;

    /** @param headers extra response headers, name/value pairs */
    public Raw(String type, byte[] body, String... headers) {
      this.type = type;
      this.body = body;
      this.headers = headers;
    }
  }

  private static volatile Tool tool;
  private static final Map<String, Route> routes = new HashMap<>();
  private static HttpServer server;

  private Server() {
  }

  /** The tool this puppet runs (null before {@link #use}). */
  public static Tool tool() {
    return tool;
  }

  /** Install the tool and its routes (before any {@link Ui#call} that should see the tool's hooks). */
  public static synchronized void use(Tool t) {
    tool = t;
    routes.clear();
    routes.put("/health", r -> t.health());
    routes.put("/capabilities", r -> t.capabilities());
    routes.put("/stats", r -> t.stats());
    routes.put("/gc", r -> {
      System.gc();
      return t.stats();
    });
    routes.put("/shutdown", r -> {
      t.shutdown();
      return Json.obj("ok", true);
    });
    routes.put("/changes", r -> ChangeFeed.since(Long.parseLong(r.q.getOrDefault("since", "-1")), // long poll on the
        Long.parseLong(r.q.getOrDefault("timeoutMs", "25000")))); // HTTP thread; never touches the UI thread
    routes.put("/icon", r -> {
      byte[] png = Ui.call(() -> IconCache.png(r.req("key")));
      return new Raw("image/png", png, "Cache-Control", "public, max-age=31536000, immutable");
    });
    routes.put("/undoMine", r -> Ui.call(() -> r.q.get("from") != null && r.q.get("to") != null
        ? Undo.undoMine(r.user, t.undoTarget(r.model()), Long.parseLong(r.q.get("from")), Long.parseLong(r.q.get("to")))
        : Undo.undoMine(r.user, t.undoTarget(r.model()))));
    t.routes(routes);
  }

  /** Start listening (after {@link #use}). */
  public static synchronized void listen(int port) throws IOException {
    if (server != null) {
      return;
    }
    server = HttpServer.create(new InetSocketAddress(port), 64);
    server.setExecutor(Executors.newFixedThreadPool(8));
    server.createContext("/", Server::handle);
    server.start();
  }

  public static synchronized boolean listening() {
    return server != null;
  }

  public static synchronized void stop() {
    if (server != null) {
      server.stop(0);
      server = null;
    }
  }

  private static String header(HttpExchange ex, List<String> names) {
    for (String n : names) {
      String v = ex.getRequestHeaders().getFirst(n);
      if (v != null) {
        return v;
      }
    }
    return null;
  }

  private static void handle(HttpExchange ex) throws IOException {
    long t = System.nanoTime();
    String path = ex.getRequestURI().getPath();
    Map<String, String> q = query(ex.getRequestURI().getRawQuery());
    Tool tl = tool;
    String user = header(ex, tl.userHeaders());
    String client = header(ex, tl.clientHeaders());
    Ui.TAG.set(new String[] { path, user, client });
    try {
      Route route;
      synchronized (Server.class) {
        route = routes.get(path);
      }
      if (route == null) {
        send(ex, 404, "application/json", bytes(Json.write(Json.obj("error", "no route " + path))), t);
        return;
      }
      Object result = route.handle(new Request(ex, path, q, user, client));
      if (result instanceof Raw) {
        Raw raw = (Raw) result;
        for (int i = 0; i + 1 < raw.headers.length; i += 2) {
          ex.getResponseHeaders().add(raw.headers[i], raw.headers[i + 1]);
        }
        send(ex, 200, raw.type, raw.body, t);
        return;
      }
      send(ex, 200, "application/json", bytes(Json.write(result)), t);
    } catch (Throwable e) {
      StringWriter sw = new StringWriter();
      e.printStackTrace(new PrintWriter(sw));
      Log.log("error on " + path + ": " + e);
      if (e instanceof HttpError) {
        HttpError h = (HttpError) e;
        send(ex, h.status(), "application/json", bytes(Json.write(h.body(sw.toString()))), t);
        return;
      }
      int code = e instanceof IllegalArgumentException ? 400 : e instanceof Ui.UiTimeoutException ? 504 : 500;
      send(ex, code, "application/json", bytes(Json.write(Json.obj("error", String.valueOf(e), "trace", sw.toString(),
          "interactions", Ui.drainEvents()))), t);
    }
  }

  /** A required query parameter. */
  public static String req(Map<String, String> q, String key) {
    String v = q.get(key);
    if (v == null || v.isEmpty()) {
      throw new IllegalArgumentException("missing parameter: " + key);
    }
    return v;
  }

  /** An optional integer parameter (a JSON client may send "3.0"). */
  public static int intParam(Map<String, String> q, String key, int dflt) {
    String v = q.get(key);
    return v == null || v.isEmpty() ? dflt : (int) Math.round(Double.parseDouble(v));
  }

  public static Map<String, String> query(String raw) {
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
