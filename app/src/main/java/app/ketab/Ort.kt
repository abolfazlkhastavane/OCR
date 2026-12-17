package app.ketab
import ai.onnxruntime.*
import java.nio.ByteBuffer
import java.nio.ByteOrder

class Out(@JvmField val data: ByteArray, @JvmField val shape: LongArray, @JvmField val type: String)

/** Thin bridge so the Python engine can run models on Android's ONNX Runtime. */
class Ort(path: String) {
    private val env = OrtEnvironment.getEnvironment()
    private val s = env.createSession(path, OrtSession.SessionOptions())
    fun inputNames(): Array<String> = s.inputNames.toTypedArray()
    fun metaKeys(): Array<String> = s.metadata.customMetadata.keys.toTypedArray()
    fun metaValue(k: String): String? = s.metadata.customMetadata[k]
    fun run(names: Array<String>, data: Array<ByteArray>, shapes: Array<LongArray>, types: Array<String>): Array<Out> {
        val feed = names.indices.associate { i ->
            val b = ByteBuffer.allocateDirect(data[i].size).order(ByteOrder.nativeOrder())
            b.put(data[i]).rewind()
            names[i] to OnnxTensor.createTensor(env, b, shapes[i], OnnxJavaType.valueOf(types[i]))
        }
        try {
            s.run(feed).use { r ->
                return r.map { e ->
                    val t = e.value as OnnxTensor
                    val b = t.byteBuffer
                    Out(ByteArray(b.remaining()).also { b.get(it) }, t.info.shape, t.info.type.name)
                }.toTypedArray()
            }
        } finally { feed.values.forEach { it.close() } }
    }
}
