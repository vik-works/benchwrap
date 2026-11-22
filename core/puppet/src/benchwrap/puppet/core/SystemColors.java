// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package benchwrap.puppet.core;

import java.lang.reflect.Field;

import org.eclipse.swt.SWT;
import org.eclipse.swt.graphics.Color;
import org.eclipse.swt.graphics.Resource;
import org.eclipse.swt.widgets.Display;

/**
 * Keeps SWT's shared standard colours alive. {@code Display.getSystemColor(SWT.COLOR_WHITE)} and its siblings are
 * single objects owned by the device, but {@code Color.dispose()} on one of them still nulls its handle, and SWT never
 * recreates it. Some tool code does exactly that (seen in Capella 7.0.1 after explorer actions), after which every new
 * image GC starts from a null background ({@code Image.internal_new_GC} takes {@code COLOR_WHITE}) and each diagram
 * export fails with "gdkRGBA is null" until the process restarts. Papyrus' SWT behaves the same.
 *
 * {@link #repair} revives a disposed standard colour in place: it copies a fresh colour's native value (and device)
 * into the shared object, so the device's slot and every holder of the old reference work again. That needs neither
 * the device's field names nor writable fields (SWT 3.130 made them static final). Cheap (17 checks); runs around
 * every UI request; a repair is logged with the request that preceded it, so the culprit can be found.
 */
public final class SystemColors {
  private SystemColors() {
  }

  /** SWT's standard colours and their values (Device.init): constant, red, green, blue, alpha */
  private static final int[][] STANDARD = {
      {SWT.COLOR_TRANSPARENT, 0xFF, 0xFF, 0xFF, 0}, {SWT.COLOR_BLACK, 0, 0, 0, 255},
      {SWT.COLOR_DARK_RED, 0x80, 0, 0, 255}, {SWT.COLOR_DARK_GREEN, 0, 0x80, 0, 255},
      {SWT.COLOR_DARK_YELLOW, 0x80, 0x80, 0, 255}, {SWT.COLOR_DARK_BLUE, 0, 0, 0x80, 255},
      {SWT.COLOR_DARK_MAGENTA, 0x80, 0, 0x80, 255}, {SWT.COLOR_DARK_CYAN, 0, 0x80, 0x80, 255},
      {SWT.COLOR_GRAY, 0xC0, 0xC0, 0xC0, 255}, {SWT.COLOR_DARK_GRAY, 0x80, 0x80, 0x80, 255},
      {SWT.COLOR_RED, 0xFF, 0, 0, 255}, {SWT.COLOR_GREEN, 0, 0xFF, 0, 255}, {SWT.COLOR_YELLOW, 0xFF, 0xFF, 0, 255},
      {SWT.COLOR_BLUE, 0, 0, 0xFF, 255}, {SWT.COLOR_MAGENTA, 0xFF, 0, 0xFF, 255}, {SWT.COLOR_CYAN, 0, 0xFF, 0xFF, 255},
      {SWT.COLOR_WHITE, 0xFF, 0xFF, 0xFF, 255}};

  private static Field handle;
  private static Field device;
  private static boolean unavailable;

  /** Revives any disposed standard colour; call on the UI thread. {@code after} names what ran before (for the log). */
  public static void repair(String after) {
    if (unavailable) {
      return;
    }
    Display display = Display.getCurrent();
    if (display == null || display.isDisposed()) {
      return;
    }
    try {
      StringBuilder fixed = null;
      for (int[] s : STANDARD) {
        Color c = display.getSystemColor(s[0]);
        if (c == null || !c.isDisposed()) {
          continue;
        }
        if (handle == null) {
          handle = Color.class.getDeclaredField("handle"); // GTK: the GdkRGBA; isDisposed() is handle == null
          handle.setAccessible(true);
          device = Resource.class.getDeclaredField("device");
          device.setAccessible(true);
        }
        Color fresh = new Color(display, s[1], s[2], s[3], s[4]);
        handle.set(c, handle.get(fresh));
        device.set(c, device.get(fresh));
        if (fixed == null) {
          fixed = new StringBuilder();
        } else {
          fixed.append(", ");
        }
        fixed.append(c.getRGB());
      }
      if (fixed != null) {
        Log.log("recreated SWT standard colour(s) disposed by tool code (" + fixed + ") after " + after);
      }
    } catch (ReflectiveOperationException | RuntimeException e) {
      unavailable = true; // another SWT: no guard rather than a broken request
      Log.log("SWT standard colour guard unavailable: " + e);
    }
  }
}
