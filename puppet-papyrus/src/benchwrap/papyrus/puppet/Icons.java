// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package benchwrap.papyrus.puppet;

import java.io.ByteArrayOutputStream;
import java.net.URL;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.HexFormat;
import java.util.IdentityHashMap;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;

import org.eclipse.emf.common.util.URI;
import org.eclipse.emf.ecore.EObject;
import org.eclipse.gmf.runtime.notation.Diagram;
import org.eclipse.jface.resource.ImageDescriptor;
import org.eclipse.jface.viewers.ILabelProvider;
import org.eclipse.papyrus.infra.architecture.ArchitectureDomainManager;
import org.eclipse.papyrus.infra.core.architecture.RepresentationKind;
import org.eclipse.papyrus.infra.gmfdiag.common.utils.DiagramUtils;
import org.eclipse.papyrus.infra.services.labelprovider.service.LabelProviderService;
import org.eclipse.swt.SWT;
import org.eclipse.swt.graphics.Image;
import org.eclipse.swt.graphics.ImageData;
import org.eclipse.swt.graphics.ImageLoader;

/**
 * Element icons as Papyrus' model explorer shows them: the model's {@link LabelProviderService} (UML item providers,
 * stereotype icons such as SysML's Block, diagram kinds). Each distinct image is encoded to PNG once and addressed by
 * a content hash (first 12 hex chars of SHA-1 of the PNG), so clients can cache {@code /icon?key=} forever; same
 * scheme as the Capella puppet. UI thread only (SWT images).
 */
final class Icons {

  /** Label providers cache their images, so identity is a cheap first-level key. */
  private static final Map<Image, String> keyByImage = new IdentityHashMap<>();
  private static final Map<String, byte[]> pngByKey = new ConcurrentHashMap<>();
  /** Images we created ourselves (from URLs: element types, representation kinds), kept for the puppet's lifetime. */
  private static final Map<String, Image> byUrl = new ConcurrentHashMap<>();

  private Icons() {
  }

  private static ILabelProvider provider(ModelService.Session s) {
    if (s.labels == null) {
      try {
        s.labels = s.registry.getService(LabelProviderService.class).getLabelProvider();
      } catch (Exception e) {
        PuppetApplication.log("no label provider service: " + e);
        s.labels = new org.eclipse.jface.viewers.LabelProvider();
      }
    }
    return s.labels;
  }

  /** @return icon key for a model element or a diagram, or null if Papyrus shows none. */
  static String key(ModelService.Session s, Object o) {
    if (o == null) {
      return null;
    }
    try {
      if (o instanceof Diagram) {
        String k = kindIcon((Diagram) o);
        if (k != null) {
          return k;
        }
      }
      return key(provider(s).getImage(o));
    } catch (RuntimeException e) {
      return null; // an icon is never worth failing a tree request
    }
  }

  /** The model explorer's label for an object (for unnamed elements: "<Package Import> PrimitiveTypes"). */
  static String text(ModelService.Session s, Object o) {
    try {
      return provider(s).getText(o);
    } catch (RuntimeException e) {
      return null;
    }
  }

  /** The representation kind's own icon (what the model explorer shows for a diagram). */
  private static String kindIcon(Diagram d) {
    var style = DiagramUtils.getPapyrusDiagramStyle(d);
    String kindId = style == null ? null : style.getDiagramKindId();
    RepresentationKind kind = kindId == null ? null
        : ArchitectureDomainManager.getInstance().getRepresentationKindById(kindId);
    if (kind == null || kind.getIcon() == null || kind.getIcon().isBlank()) {
      return null;
    }
    return keyOfUri(kind, kind.getIcon());
  }

  /** An icon given as a (platform:/plugin/...) URI string, possibly relative to the model object declaring it. */
  static String keyOfUri(EObject declaredIn, String icon) {
    if (icon == null || icon.isBlank()) {
      return null;
    }
    try {
      URI u = URI.createURI(icon);
      if (u.isRelative() && declaredIn != null && declaredIn.eResource() != null) {
        u = u.resolve(declaredIn.eResource().getURI());
      }
      return key(new URL(u.toString()));
    } catch (Exception e) {
      return null;
    }
  }

  /** @return icon key for an image URL (element types, creation menus); null-safe */
  static String key(URL url) {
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

  /** @return icon key for an image; null-safe */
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
