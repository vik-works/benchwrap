// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package benchwrap.puppet.core;

import java.util.Map;
import java.util.function.Function;
import java.util.function.Supplier;

import org.eclipse.emf.ecore.EAttribute;
import org.eclipse.emf.ecore.EDataType;
import org.eclipse.emf.ecore.EEnum;
import org.eclipse.emf.ecore.EEnumLiteral;
import org.eclipse.emf.ecore.EObject;
import org.eclipse.emf.ecore.EReference;
import org.eclipse.emf.ecore.EStructuralFeature;
import org.eclipse.emf.ecore.util.EcoreUtil;

/**
 * The tool-independent parts of {@code /object} and {@code /set}: reflective EMF property kinds, value conversion, and
 * the optimistic concurrency of edits. Every edit names the version of the object it was based on (the change-feed seq
 * of the object's last change, see {@link ChangeFeed#version}); if the object changed since, the edit is refused with
 * the current value ({@link Conflict}, 409) instead of silently overwriting someone else's change.
 */
public final class Properties {

  /** 409: the object changed after the client loaded it. */
  public static final class Conflict extends HttpError {
    private static final long serialVersionUID = 1L;
    public final Map<String, Object> data;

    public Conflict(Map<String, Object> data) {
      super("conflict: " + data);
      this.data = data;
    }

    @Override
    public int status() {
      return 409;
    }

    @Override
    public Map<String, Object> body(String trace) {
      return Json.obj("error", "conflict", "conflict", data);
    }
  }

  private Properties() {
  }

  /**
   * Whether a feature can be set by {@code /set} at all, whatever the object: not derived, changeable, single-valued,
   * not transient, not an id, not containment.
   */
  public static boolean settable(EStructuralFeature f) {
    if (f.isDerived() || !f.isChangeable() || f.isMany() || f.isTransient()
        || f instanceof EAttribute && ((EAttribute) f).isID()) {
      return false;
    }
    if (f instanceof EReference && (((EReference) f).isContainment() || ((EReference) f).isContainer())) {
      return false;
    }
    return true;
  }

  /** Editor kind for the UI. */
  public static String kind(EStructuralFeature f) {
    if (f instanceof EReference) {
      return "reference";
    }
    EDataType t = ((EAttribute) f).getEAttributeType();
    if (t instanceof EEnum) {
      return "enum";
    }
    Class<?> c = t.getInstanceClass();
    if (c == String.class) {
      return "string";
    }
    if (c == boolean.class || c == Boolean.class) {
      return "boolean";
    }
    if (c == int.class || c == Integer.class || c == long.class || c == Long.class || c == short.class) {
      return "integer";
    }
    if (c == double.class || c == Double.class || c == float.class || c == Float.class) {
      return "number";
    }
    return "other";
  }

  /**
   * Refuse an edit based on an older version of {@code id} (unless forced), naming who changed it last.
   *
   * @param value the current value, as {@code /set} would display it (only asked for a conflict)
   */
  public static void checkVersion(String id, String feature, long base, boolean force, Supplier<Object> value) {
    long current = ChangeFeed.version(id);
    if (!force && current > base) {
      ChangeFeed.Entry last = ChangeFeed.lastChange(id);
      throw new Conflict(Json.obj("id", id, "feature", feature, "baseVersion", base, "version", current, "value",
          value.get(), "by", last == null ? null : last.user, "route", last == null ? null : last.route));
    }
  }

  /** A JSON value for an attribute: enum literal by name, else EMF's own literal parser (what the XMI loader does). */
  public static Object attributeValue(EAttribute f, Object v) {
    EDataType t = f.getEAttributeType();
    if (v == null) {
      return null;
    }
    if (t instanceof EEnum) {
      EEnumLiteral l = ((EEnum) t).getEEnumLiteral(String.valueOf(v));
      if (l == null) {
        throw new IllegalArgumentException("no literal " + v + " in " + t.getName());
      }
      return l.getInstance();
    }
    return EcoreUtil.createFromString(t, String.valueOf(v));
  }

  /** A value as {@code /set} reports it: objects by id. */
  public static String display(Object v, Function<EObject, String> id) {
    if (v instanceof EObject) {
      return id.apply((EObject) v);
    }
    return v == null ? null : String.valueOf(v);
  }

  /**
   * After the edit's command ran: mark the edited object, publish the change-feed entry now (so the version reported
   * is the one this edit produced) and answer {@code /set}.
   */
  public static Map<String, Object> published(String id, String feature, Object value, long startNanos) {
    ChangeFeed.annotateTarget(id);
    ChangeFeed.flush();
    return Json.obj("id", id, "feature", feature, "value", value, "version", ChangeFeed.version(id), "ms",
        (System.nanoTime() - startNanos) / 1_000_000, "interactions", Ui.drainEvents());
  }
}
