// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package benchwrap.puppet.core;

import org.eclipse.emf.ecore.EObject;
import org.eclipse.emf.ecore.util.EcoreUtil;

/** Element ids as clients see them: the object's EMF id, else its URI fragment in its resource. */
public final class Ids {

  private Ids() {
  }

  /** @return the EMF id, else the URI fragment; null for null or for an object without id outside any resource */
  public static String id(EObject o) {
    if (o == null) {
      return null;
    }
    String id = EcoreUtil.getID(o);
    if (id != null) {
      return id;
    }
    if (o.eResource() != null) {
      return o.eResource().getURIFragment(o);
    }
    return null;
  }
}
