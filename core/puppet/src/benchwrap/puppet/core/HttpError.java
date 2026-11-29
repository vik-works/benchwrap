// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package benchwrap.puppet.core;

import java.util.Map;

/** An error with its own HTTP status and JSON body (409 conflict, 403 read-only, ...). */
public abstract class HttpError extends RuntimeException {
  private static final long serialVersionUID = 1L;

  protected HttpError(String message) {
    super(message);
  }

  public abstract int status();

  /** @param trace the stack trace, for bodies that include it */
  public abstract Map<String, Object> body(String trace);
}
