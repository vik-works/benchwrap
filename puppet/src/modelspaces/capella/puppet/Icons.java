// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package modelspaces.capella.puppet;

import java.io.ByteArrayOutputStream;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.HexFormat;
import java.util.IdentityHashMap;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;

import org.eclipse.swt.SWT;
import org.eclipse.swt.graphics.Image;
import org.eclipse.swt.graphics.ImageData;
import org.eclipse.swt.graphics.ImageLoader;
import org.polarsys.capella.core.platform.sirius.ui.navigator.viewer.CapellaNavigatorLabelProvider;

/**
 * Element icons exactly as Capella's Project Explorer shows them: we ask Capella's own navigator label provider (item
 * providers, Part/abstract-type rules, representation-kind icons, decorations). Each distinct image is encoded to PNG
 * once and addressed by a content hash, so clients can cache /icon?key= forever. UI thread only (SWT images).
 */
final class Icons {

  private static CapellaNavigatorLabelProvider provider;
  /** The label provider caches its images, so identity is a cheap first-level key. */
  private static final Map<Image, String> keyByImage = new IdentityHashMap<>();
  private static final Map<String, byte[]> pngByKey = new ConcurrentHashMap<>();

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
      String k = keyByImage.get(img);
      if (k == null) {
        byte[] png = png(img.getImageData());
        k = HexFormat.of().formatHex(MessageDigest.getInstance("SHA-1").digest(png), 0, 6);
        pngByKey.putIfAbsent(k, png);
        keyByImage.put(img, k);
      }
      return k;
    } catch (RuntimeException | NoSuchAlgorithmException e) {
      return null; // an icon is never worth failing a tree request
    }
  }

  /** @return icon key for an image (palette tools, sections); null-safe */
  static String key(Image img) {
    if (img == null || img.isDisposed()) {
      return null;
    }
    try {
      String k = keyByImage.get(img);
      if (k == null) {
        byte[] png = png(img.getImageData());
        k = HexFormat.of().formatHex(MessageDigest.getInstance("SHA-1").digest(png), 0, 6);
        pngByKey.putIfAbsent(k, png);
        keyByImage.put(img, k);
      }
      return k;
    } catch (RuntimeException | NoSuchAlgorithmException e) {
      return null;
    }
  }

  /**
   * For short-lived images (menu items: contributions may create a new Image each time a menu shows): keyed by content
   * only, the Image itself is not remembered.
   */
  static String keyTransient(Image img) {
    if (img == null || img.isDisposed()) {
      return null;
    }
    try {
      byte[] png = png(img.getImageData());
      String k = HexFormat.of().formatHex(MessageDigest.getInstance("SHA-1").digest(png), 0, 6);
      pngByKey.putIfAbsent(k, png);
      return k;
    } catch (RuntimeException | NoSuchAlgorithmException e) {
      return null;
    }
  }

  static byte[] png(String key) {
    byte[] b = pngByKey.get(key);
    if (b == null) {
      throw new IllegalArgumentException("unknown icon " + key);
    }
    return b;
  }

  private static byte[] png(ImageData data) {
    ImageLoader l = new ImageLoader();
    l.data = new ImageData[] { data };
    ByteArrayOutputStream out = new ByteArrayOutputStream();
    l.save(out, SWT.IMAGE_PNG);
    return out.toByteArray();
  }

  static int size() {
    return pngByKey.size();
  }
}
