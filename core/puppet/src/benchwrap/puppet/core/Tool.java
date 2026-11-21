// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package benchwrap.puppet.core;

import java.util.List;
import java.util.Map;
import java.util.Set;

import org.eclipse.swt.widgets.Shell;

/**
 * What a modelling tool's puppet bundle plugs into the core: its identity and capabilities, how a request names a
 * model, its routes, and the few hooks the shared parts (HTTP server, UI thread, change feed, per-user undo) need.
 * One instance per puppet, handed to {@link Server#use}.
 */
public interface Tool {

  /** {@code GET /health} body. */
  Map<String, Object> health();

  /** {@code GET /capabilities} body (core/docs/puppet-api.md §4). */
  Map<String, Object> capabilities();

  /** {@code GET /stats} (and {@code POST /gc}) body. */
  Object stats();

  /** {@code POST /shutdown}: stop the application (asynchronously). */
  void shutdown();

  /** The model handle of a request (its workspace path), from the query; throws IllegalArgumentException if absent. */
  String model(Map<String, String> query);

  /** Register the tool's routes; they may replace core routes of the same path. */
  void routes(Map<String, Server.Route> routes);

  /** Routes whose transactions are consequences, never changes of their own: not published in the change feed. */
  Set<String> readOnlyRoutes();

  /** The fields of a change-feed entry between {@code time} and {@code user}: the model handle and the route. */
  Map<String, Object> feedHead(String model, String route);

  /** For {@code POST /undoMine}: the open model's command stack and how to undo its top. UI thread. */
  Undo.Target undoTarget(String model) throws Exception;

  /** Request headers naming the user (first present wins). */
  default List<String> userHeaders() {
    return List.of("X-Puppet-User");
  }

  /** Request headers naming the client (first present wins). */
  default List<String> clientHeaders() {
    return List.of("X-Puppet-Client");
  }

  /** UI thread, before a request's work runs. */
  default void beginRequest() {
  }

  /** UI thread, after a request's work ran (also on failure), before its change-feed entry is published. */
  default void endRequest(String[] tag) {
  }

  /** UI thread: answer a known modal dialog itself; true if handled (closed), false to let the watchdog cancel it. */
  default boolean handleDialog(Shell shell) {
    return false;
  }
}
