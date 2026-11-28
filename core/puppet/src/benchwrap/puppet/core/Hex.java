// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package benchwrap.puppet.core;

/** java.util.HexFormat stand-in (Capella 5.1 runs Java 14). */
public final class Hex {
  private Hex() {
  }

  public static String of(byte[] b, int from, int to) {
    StringBuilder sb = new StringBuilder();
    for (int i = from; i < to; i++) {
      sb.append(String.format("%02x", b[i] & 0xff));
    }
    return sb.toString();
  }
}
