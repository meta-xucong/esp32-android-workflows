package org.phoneflow.hid;

import java.nio.ByteBuffer;
import java.nio.charset.CharacterCodingException;
import java.nio.charset.StandardCharsets;
import java.util.Arrays;

/** Offline-testable framing only. No input log, clipboard, disk or network. */
public final class Decoder {
    private final byte[] data = new byte[4098];
    private int used, digits, number, device = -1;
    private long last;

    public void reset() {
        Arrays.fill(data, (byte) 0);
        device = -1;
        used = digits = number = 0;
    }

    public String accept(int id, int symbol, long now) {
        if (id < 0 || now < last || now - last > 8000) reset();
        last = now;
        if (symbol == 10 && id >= 0) {
            reset();
            device = id;
            return null;
        }
        if (device < 0 || device != id || symbol < 0 || symbol > 11) {
            reset();
            return null;
        }
        if (symbol == 11) {
            try {
                if (digits != 0 || used < 3 || length() != used - 2) return null;
                String s = StandardCharsets.UTF_8.newDecoder().decode(ByteBuffer.wrap(data, 2, used-2)).toString();
                for (int i = 0; i < s.length(); i++) {
                    if (Character.isISOControl(s.charAt(i))) return null;
                }
                return s;
            } catch (CharacterCodingException invalid) {
                return null;
            } finally {
                reset();
            }
        }
        number = 10 * number + symbol;
        if (++digits == 3) {
            if (number > 255 || used >= data.length) {
                reset();
                return null;
            }
            data[used++] = (byte) number;
            digits = number = 0;
            if (used >= 2 && (length() > 4096 || used > 2 + length())) reset();
        }
        return null;
    }

    private int length() {
        return (data[0] & 255) * 256 + (data[1] & 255);
    }
}
