// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package benchwrap.puppet.core;

import java.util.Map;

/** 501: the route exists, but this tool version has no API for it (e.g. a Capella 7 feature on Capella 5.1). */
public class NotAvailable extends HttpError {
  private static final long serialVersionUID = 1L;

  public NotAvailable(String message) {
    super(message);
  }

  @Override
  public int status() {
    return 501;
  }

  @Override
  public Map<String, Object> body(String trace) {
    return Json.obj("error", getMessage(), "notAvailable", true, "interactions", Ui.drainEvents());
  }
}
