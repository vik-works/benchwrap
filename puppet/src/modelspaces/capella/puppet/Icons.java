// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package modelspaces.capella.puppet;

import org.eclipse.swt.graphics.Image;
import org.polarsys.capella.core.platform.sirius.ui.navigator.viewer.CapellaNavigatorLabelProvider;

import benchwrap.puppet.core.IconCache;

/**
 * Element icons exactly as Capella's Project Explorer shows them: we ask Capella's own navigator label provider (item
 * providers, Part/abstract-type rules, representation-kind icons, decorations). The images are keyed and served by
 * the core's {@link IconCache}, so clients can cache /icon?key= forever. UI thread only (SWT images).
 */
final class Icons {

  private static CapellaNavigatorLabelProvider provider;

  private Icons() {
  }

  /** @return icon key for a model object or representation descriptor, or null if Capella shows none. */
  static String key(Object o) {
    if (o == null) {
      return null;
    }
    try {
      if (provider == null) {
        provider = new CapellaNavigatorLabelProvider();
      }
      Image img = provider.getImage(o);
      if (img == null || img.isDisposed()) {
        return null;
      }
      return IconCache.key(img);
    } catch (RuntimeException e) {
      return null; // an icon is never worth failing a tree request
    }
  }

  /** @return icon key for an image (palette tools, sections); null-safe */
  static String key(Image img) {
    return IconCache.key(img);
  }

  /** Short-lived images (menu items): keyed by content only. */
  static String keyTransient(Image img) {
    return IconCache.keyTransient(img);
  }
}
