// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package benchwrap.puppet.core;

import java.io.ByteArrayOutputStream;
import java.net.URL;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.HexFormat;
import java.util.IdentityHashMap;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;

import org.eclipse.jface.resource.ImageDescriptor;
import org.eclipse.swt.SWT;
import org.eclipse.swt.graphics.Image;
import org.eclipse.swt.graphics.ImageData;
import org.eclipse.swt.graphics.ImageLoader;

/**
 * Icons by key: each distinct image is encoded to PNG once and addressed by a content hash (first 12 hex chars of the
 * SHA-1 of the PNG), so clients can cache {@code /icon?key=} forever. Which image an element has is the tool's
 * business (its label provider); this is only the cache. UI thread only (SWT images).
 */
public final class IconCache {

  /** Label providers cache their images, so identity is a cheap first-level key. */
  private static final Map<Image, String> keyByImage = new IdentityHashMap<>();
  private static final Map<String, byte[]> pngByKey = new ConcurrentHashMap<>();
  /** Images we created ourselves (from URLs), kept for the puppet's lifetime. */
  private static final Map<String, Image> byUrl = new ConcurrentHashMap<>();

  private IconCache() {
  }

  /** @return icon key for an image; null-safe */
  public static String key(Image img) {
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
  public static String keyTransient(Image img) {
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

  /** @return icon key for an image URL (element types, creation menus); null-safe */
  public static String key(URL url) {
    if (url == null) {
      return null;
    }
    try {
      Image img = byUrl.computeIfAbsent(url.toString(), k -> {
        Image i = ImageDescriptor.createFromURL(url).createImage(false);
        return i == null ? NONE : i;
      });
      return img == NONE ? null : key(img);
    } catch (RuntimeException e) {
      return null;
    }
  }

  private static final Image NONE = null;

  /** {@code GET /icon?key=}: the PNG. */
  public static byte[] png(String key) {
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

  public static int size() {
    return pngByKey.size();
  }
}
