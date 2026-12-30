import org.phoneflow.hid.Decoder;
import java.nio.charset.StandardCharsets;

public final class DecoderTest {
    static Decoder d = new Decoder();
    static long now;
    static String step(int id, int symbol) {
        return d.accept(id,symbol,++now);
    }
    static void write(int b) {
        step(4,b/100); step(4,(b/10)%10); step(4,b%10);
    }
    static void check(boolean b) {
        if (!b) throw new AssertionError();
    }
    static void start(int size) {
        step(4,10); write(size/256);write(size%256);
    }
    public static void main(String[] args) {
        String text = "你好，世界！ 123 🌍";
        byte[] raw = text.getBytes(StandardCharsets.UTF_8);
        start(raw.length);
        for(byte b:raw)write(b&255);
        check(text.equals(step(4,11)));
        check(step(4,11)==null);
        start(3);write(65);check(step(4,11)==null);
        start(1);write(65);check(step(5,11)==null);
        start(1);write(65);now+=8001;check(step(4,11)==null);
        start(1);write(10);check(step(4,11)==null);
        start(1);write(255);check(step(4,11)==null);
        start(4097);write(65);check(step(4,11)==null);
        start(1);write(65);d.reset();check(step(4,11)==null);
        System.out.println("UTF-8, device, session, timeout, invalid and incomplete frames OK");
    }
}
