// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package benchwrap.puppet.core;

import java.util.Map;

import org.eclipse.emf.common.util.URI;
import org.eclipse.emf.ecore.EObject;
import org.eclipse.emf.ecore.resource.Resource;

/** Model federation, tool-independent parts: the read-only refusal (403) and how resources are named. */
public final class Resources {

  /** 403: the element lives in a resource this session must not change. */
  public static class ReadOnly extends HttpError {
    private static final long serialVersionUID = 1L;
    public final Map<String, Object> data;

    public ReadOnly(String message, Map<String, Object> data) {
      super(message);
      this.data = data;
    }

    @Override
    public int status() {
      return 403;
    }

    @Override
    public Map<String, Object> body(String trace) {
      return Json.obj("error", getMessage(), "readOnly", data, "trace", trace, "interactions", Ui.drainEvents());
    }
  }

  private Resources() {
  }

  /** The workspace path of a resource, or null if it is not in the workspace. */
  public static String path(Resource r) {
    URI u = r.getURI();
    return u != null && u.isPlatformResource() ? u.toPlatformString(true) : null;
  }

  /** The URI of the resource holding o, or null. */
  public static String uri(EObject o) {
    Resource r = o == null ? null : o.eResource();
    return r == null ? null : r.getURI().toString();
  }
}
