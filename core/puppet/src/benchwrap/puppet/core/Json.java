// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package benchwrap.puppet.core;

import java.util.ArrayList;
import java.util.Collection;
import java.util.List;
import java.util.LinkedHashMap;
import java.util.Map;

/** Minimal JSON writer + parser; avoids dragging a JSON library into the OSGi wiring for a spike. */
public final class Json {

  private Json() {
  }

  public static Map<String, Object> obj(Object... kv) {
    Map<String, Object> m = new LinkedHashMap<>();
    for (int i = 0; i + 1 < kv.length; i += 2) {
      m.put(String.valueOf(kv[i]), kv[i + 1]);
    }
    return m;
  }

  public static String write(Object o) {
    StringBuilder sb = new StringBuilder();
    write(o, sb);
    return sb.toString();
  }

  private static void write(Object o, StringBuilder sb) {
    if (o == null) {
      sb.append("null");
    } else if (o instanceof String) {
      str((String) o, sb);
    } else if (o instanceof Number || o instanceof Boolean) {
      sb.append(o);
    } else if (o instanceof Map) {
      sb.append('{');
      boolean first = true;
      for (Map.Entry<?, ?> e : ((Map<?, ?>) o).entrySet()) {
        if (!first) {
          sb.append(',');
        }
        first = false;
        str(String.valueOf(e.getKey()), sb);
        sb.append(':');
        write(e.getValue(), sb);
      }
      sb.append('}');
    } else if (o instanceof Collection) {
      sb.append('[');
      boolean first = true;
      for (Object v : (Collection<?>) o) {
        if (!first) {
          sb.append(',');
        }
        first = false;
        write(v, sb);
      }
      sb.append(']');
    } else {
      str(o.toString(), sb);
    }
  }

  private static void str(String s, StringBuilder sb) {
    sb.append('"');
    for (int i = 0; i < s.length(); i++) {
      char c = s.charAt(i);
      switch (c) {
      case '"':
        sb.append("\\\"");
        break;
      case '\\':
        sb.append("\\\\");
        break;
      case '\n':
        sb.append("\\n");
        break;
      case '\r':
        sb.append("\\r");
        break;
      case '\t':
        sb.append("\\t");
        break;
      default:
        if (c < 0x20) {
          sb.append(String.format("\\u%04x", (int) c));
        } else {
          sb.append(c);
        }
      }
    }
    sb.append('"');
  }

  // ---------------------------------------------------------------- parser (objects, arrays, strings, numbers as Double)

  public static Object parse(String s) {
    int[] i = { 0 };
    Object v = value(s, i);
    ws(s, i);
    if (i[0] != s.length()) {
      throw new IllegalArgumentException("trailing JSON at " + i[0]);
    }
    return v;
  }

  private static void ws(String s, int[] i) {
    while (i[0] < s.length() && Character.isWhitespace(s.charAt(i[0]))) {
      i[0]++;
    }
  }

  private static Object value(String s, int[] i) {
    ws(s, i);
    if (i[0] >= s.length()) {
      throw new IllegalArgumentException("unexpected end of JSON");
    }
    char c = s.charAt(i[0]);
    if (c == '{') {
      i[0]++;
      Map<String, Object> m = new LinkedHashMap<>();
      ws(s, i);
      if (s.charAt(i[0]) == '}') {
        i[0]++;
        return m;
      }
      while (true) {
        ws(s, i);
        String k = string(s, i);
        ws(s, i);
        expect(s, i, ':');
        m.put(k, value(s, i));
        ws(s, i);
        if (s.charAt(i[0]) == ',') {
          i[0]++;
          continue;
        }
        expect(s, i, '}');
        return m;
      }
    }
    if (c == '[') {
      i[0]++;
      List<Object> l = new ArrayList<>();
      ws(s, i);
      if (s.charAt(i[0]) == ']') {
        i[0]++;
        return l;
      }
      while (true) {
        l.add(value(s, i));
        ws(s, i);
        if (s.charAt(i[0]) == ',') {
          i[0]++;
          continue;
        }
        expect(s, i, ']');
        return l;
      }
    }
    if (c == '"') {
      return string(s, i);
    }
    if (s.startsWith("true", i[0])) {
      i[0] += 4;
      return Boolean.TRUE;
    }
    if (s.startsWith("false", i[0])) {
      i[0] += 5;
      return Boolean.FALSE;
    }
    if (s.startsWith("null", i[0])) {
      i[0] += 4;
      return null;
    }
    int st = i[0];
    while (i[0] < s.length() && "+-0123456789.eE".indexOf(s.charAt(i[0])) >= 0) {
      i[0]++;
    }
    if (st == i[0]) {
      throw new IllegalArgumentException("bad JSON at " + st);
    }
    return Double.valueOf(s.substring(st, i[0]));
  }

  private static void expect(String s, int[] i, char c) {
    if (i[0] >= s.length() || s.charAt(i[0]) != c) {
      throw new IllegalArgumentException("expected '" + c + "' at " + i[0]);
    }
    i[0]++;
  }

  private static String string(String s, int[] i) {
    expect(s, i, '"');
    StringBuilder sb = new StringBuilder();
    while (true) {
      char c = s.charAt(i[0]++);
      if (c == '"') {
        return sb.toString();
      }
      if (c == '\\') {
        char e = s.charAt(i[0]++);
        switch (e) {
        case 'n': sb.append('\n'); break;
        case 't': sb.append('\t'); break;
        case 'r': sb.append('\r'); break;
        case 'b': sb.append('\b'); break;
        case 'f': sb.append('\f'); break;
        case 'u': sb.append((char) Integer.parseInt(s.substring(i[0], i[0] + 4), 16)); i[0] += 4; break;
        default: sb.append(e);
        }
      } else {
        sb.append(c);
      }
    }
  }
}
