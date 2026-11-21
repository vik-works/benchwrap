// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package benchwrap.papyrus.puppet;

import java.net.URL;

import org.eclipse.emf.common.util.URI;
import org.eclipse.emf.ecore.EObject;
import org.eclipse.gmf.runtime.notation.Diagram;
import org.eclipse.jface.viewers.ILabelProvider;
import org.eclipse.papyrus.infra.architecture.ArchitectureDomainManager;
import org.eclipse.papyrus.infra.core.architecture.RepresentationKind;
import org.eclipse.papyrus.infra.gmfdiag.common.utils.DiagramUtils;
import org.eclipse.papyrus.infra.services.labelprovider.service.LabelProviderService;
import org.eclipse.swt.graphics.Image;

import benchwrap.puppet.core.IconCache;

/**
 * Element icons as Papyrus' model explorer shows them: the model's {@link LabelProviderService} (UML item providers,
 * stereotype icons such as SysML's Block, diagram kinds). The images are keyed and served by the core's
 * {@link IconCache}, so clients can cache {@code /icon?key=} forever. UI thread only (SWT images).
 */
final class Icons {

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
    return IconCache.key(url);
  }

  /** @return icon key for an image; null-safe */
  static String key(Image img) {
    return IconCache.key(img);
  }
}
