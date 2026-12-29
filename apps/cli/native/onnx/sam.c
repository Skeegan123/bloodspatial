// SDK boundary for the pinned YOLOX-S and SAM 2.1 graphs. One serial owner.
// Blood supplies borrowed, contiguous tensors. Only the current image's
// embeddings survive a call, and are shared by all its box prompts.
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <stdio.h>
#ifdef _WIN32
#include <windows.h>
#define API __declspec(dllexport)
#else
#define API __attribute__((visibility("default")))
#endif
#include <onnxruntime_c_api.h>
#ifdef BSFM_DIRECTML
#include <dml_provider_factory.h>
// DirectML.h exposes C++ interfaces. Only the factory and IUnknown are needed here.
STDAPI DMLCreateDevice(ID3D12Device *, UINT, REFIID, void **);
static const IID dml_device_id = {0x6dbd6437,0x96fd,0x423f,{0xa9,0x8c,0xae,0x5e,0x7c,0x2a,0x57,0x3f}};
#endif

static const OrtApi *ort;
static OrtEnv *env;
static OrtMemoryInfo *host, *gpu;
static OrtSessionOptions *options;
static OrtSession *detector, *encoder, *decoder;
static ORTCHAR_T *encoder_path, *decoder_path;
static OrtValue *embedding[3];
static const char *const features[] = {"image_embeddings.0", "image_embeddings.1", "image_embeddings.2"};

static int ok(OrtStatus *status) {
    if (!status) return 1;
    fprintf(stderr, "Mask inference: %.512s\n", ort->GetErrorMessage(status));
    ort->ReleaseStatus(status);
    return 0;
}

static ORTCHAR_T *filename(const uint8_t *data, size_t n) {
    if (!data || !n || n > 131072 || memchr(data, 0, n)) return NULL;
#ifdef _WIN32
    wchar_t *p = calloc(n+1, sizeof *p);
    if (p && !MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, (const char *)data, (int)n, p, (int)n)) {
        free(p);
        return NULL;
    }
#else
    char *p = calloc(n+1, 1);
    if (p) memcpy(p, data, n);
#endif
    return p;
}

static void discard_image(void) {
    for (int i = 0; i < 3; ++i) {
        if (embedding[i]) ort->ReleaseValue(embedding[i]);
        embedding[i] = NULL;
    }
}

API int32_t bsfm_sam_close_v1(void) {
    discard_image();
    if (decoder) ort->ReleaseSession(decoder);
    if (encoder) ort->ReleaseSession(encoder);
    if (detector) ort->ReleaseSession(detector);
    if (options) ort->ReleaseSessionOptions(options);
    if (gpu) ort->ReleaseMemoryInfo(gpu);
    gpu = NULL;
    if (host) ort->ReleaseMemoryInfo(host);
    if (env) ort->ReleaseEnv(env);
    free(encoder_path);
    free(decoder_path);
    encoder_path = decoder_path = NULL;
    encoder = decoder = detector = NULL;
    options = NULL;
    host = NULL;
    env = NULL;
    ort = NULL;
    return 1;
}

static int accelerator(uint32_t device) {
    if (!device) return 1;
#ifdef BSFM_DIRECTML
    const OrtDmlApi *dml = NULL;
    // Shared device and queue are required when passing GPU tensors across sessions.
    ID3D12Device *d3d = NULL;
    ID3D12CommandQueue *queue = NULL;
    IUnknown *ml = NULL;
    D3D12_COMMAND_QUEUE_DESC desc = { .Type = D3D12_COMMAND_LIST_TYPE_DIRECT };
    int valid = device == 1 && ok(ort->DisableMemPattern(options)) &&
        ok(ort->GetExecutionProviderApi("DML", ORT_API_VERSION, (const void **)&dml)) && dml &&
        ok(ort->CreateMemoryInfo("DML", OrtDeviceAllocator, 0, OrtMemTypeDefault, &gpu)) &&
        SUCCEEDED(D3D12CreateDevice(NULL, D3D_FEATURE_LEVEL_11_0, &IID_ID3D12Device, (void **)&d3d)) &&
        SUCCEEDED(d3d->lpVtbl->CreateCommandQueue(d3d, &desc, &IID_ID3D12CommandQueue, (void **)&queue)) &&
        SUCCEEDED(DMLCreateDevice(d3d, 0, &dml_device_id, (void **)&ml)) &&
        ok(dml->SessionOptionsAppendExecutionProvider_DML1(options, (IDMLDevice *)ml, queue));
    if (ml) ml->lpVtbl->Release(ml);
    if (queue) queue->lpVtbl->Release(queue);
    if (d3d) d3d->lpVtbl->Release(d3d);
    return valid;
#else
    return 0;
#endif
}

API int32_t bsfm_sam_open_v1(const uint8_t *det, size_t nd, const uint8_t *enc, size_t ne,
                             const uint8_t *dec, size_t nm, uint32_t threads, uint32_t device) {
    if (ort || !threads || threads > 64 || strcmp(OrtGetApiBase()->GetVersionString(), "1.22.1")) return 0;
    ort = OrtGetApiBase()->GetApi(ORT_API_VERSION);
    if (!ort) return 0;
    ORTCHAR_T *path = filename(det, nd);
    encoder_path = filename(enc, ne);
    decoder_path = filename(dec, nm);
    OrtThreadingOptions *pool = NULL;
    int valid = path && encoder_path && decoder_path &&
        ok(ort->CreateThreadingOptions(&pool)) &&
        ok(ort->SetGlobalIntraOpNumThreads(pool, (int)threads)) &&
        ok(ort->SetGlobalInterOpNumThreads(pool, 1)) &&
        ok(ort->SetGlobalSpinControl(pool, 0)) &&
        ok(ort->CreateEnvWithGlobalThreadPools(ORT_LOGGING_LEVEL_ERROR, "bsfm", pool, &env)) &&
        ok(ort->DisableTelemetryEvents(env)) &&
        ok(ort->CreateCpuMemoryInfo(OrtDeviceAllocator, OrtMemTypeDefault, &host)) &&
        ok(ort->CreateSessionOptions(&options)) &&
        ok(ort->DisablePerSessionThreads(options)) &&
        // Three long-lived sessions otherwise retain independent high-water arenas.
        ok(ort->DisableCpuMemArena(options)) &&
        ok(ort->AddFreeDimensionOverrideByName(options, "batch_size", 1)) &&
        accelerator(device) && ok(ort->CreateSession(env, path, options, &detector));
    if (pool) ort->ReleaseThreadingOptions(pool);
    free(path);
    if (!valid) bsfm_sam_close_v1();
    return valid;
}

static int tensor(OrtValue **v, const void *data, size_t bytes, const int64_t *dims,
                  size_t rank, ONNXTensorElementDataType type) {
    return ok(ort->CreateTensorWithDataAsOrtValue(host, (void *)data, bytes, dims, rank, type, v));
}
#define FLOAT ONNX_TENSOR_ELEMENT_DATA_TYPE_FLOAT

API int32_t bsfm_sam_detect_v1(const float *image, size_t n, float *boxes, size_t count) {
    discard_image();
    if (!detector || !image || n != 3*640*640 || !boxes || count != 8400*85) return 0;
    OrtValue *input = NULL, *output = NULL;
    const char *src = "images", *dst = "output";
    int valid = tensor(&input, image, n*sizeof(float), (int64_t[]){1,3,640,640}, 4, FLOAT) &&
        tensor(&output, boxes, count*sizeof(float), (int64_t[]){1,8400,85}, 3, FLOAT);
    if (valid) {
        const OrtValue *feed = input;
        valid = ok(ort->Run(detector, NULL, &src, &feed, 1, &dst, 1, &output));
    }
    if (input) ort->ReleaseValue(input);
    if (output) ort->ReleaseValue(output);
    return valid;
}

// Leave feature maps on the shared device between encoder and box prompts.
static int encode_gpu(const char *name, const OrtValue *input) {
    OrtIoBinding *io = NULL;
    OrtAllocator *allocator = NULL;
    OrtValue **bound = NULL;
    size_t n = 0;
    int valid = ok(ort->CreateIoBinding(encoder, &io)) && ok(ort->BindInput(io, name, input));
    for (int i = 0; valid && i < 3; ++i)
        valid = ok(ort->BindOutputToDevice(io, features[i], gpu));
    if (valid) valid = ok(ort->RunWithBinding(encoder, NULL, io)) &&
        ok(ort->GetAllocatorWithDefaultOptions(&allocator)) &&
        ok(ort->GetBoundOutputValues(io, allocator, &bound, &n)) && n == 3;
    if (bound) {
        for (size_t i = 0; i < n; ++i) {
            if (valid) embedding[i] = bound[i];
            else ort->ReleaseValue(bound[i]);
        }
        allocator->Free(allocator, bound);
    }
    if (io) ort->ReleaseIoBinding(io);
    return valid;
}

API int32_t bsfm_sam_encode_v1(const float *image, size_t n) {
    discard_image();
    if (!detector || !image || n != 3*1024*1024) return 0;
    // No SAM session, arena or weights on an empty scene.
    if (!encoder && !ok(ort->CreateSession(env, encoder_path, options, &encoder))) return 0;
    OrtValue *input = NULL;
    const char *src = "pixel_values";
    if (!tensor(&input, image, n*sizeof(float), (int64_t[]){1,3,1024,1024}, 4, FLOAT)) return 0;
    const OrtValue *feed = input;
    int valid = gpu ? encode_gpu(src, feed) : ok(ort->Run(encoder, NULL, &src, &feed, 1, features, 3, embedding));
    ort->ReleaseValue(input);
    if (!valid) discard_image();
    return valid;
}

API int32_t bsfm_sam_decode_v1(const float *box, size_t n, float *scores, size_t ns, float *masks, size_t nm, uint32_t last) {
    if (!embedding[0] || !embedding[1] || !embedding[2] || !box || n != 4 ||
        !scores || ns != 4 || !masks || nm != 3*256*256) return 0;
    if (!decoder && !ok(ort->CreateSession(env, decoder_path, options, &decoder))) return 0;
    const char *inputs[] = {"input_points", "input_labels", "input_boxes", features[0], features[1], features[2]};
    const char *outputs[] = {"iou_scores", "object_score_logits", "pred_masks"};
    OrtValue *in[3] = {0}, *out[3] = {0};
    // An empty point sequence is a box-only prompt, with no synthetic clicks.
    int64_t empty = 0;
    int valid = tensor(&in[0], &empty, 0, (int64_t[]){1,1,0,2}, 4, FLOAT) &&
        tensor(&in[1], &empty, 0, (int64_t[]){1,1,0}, 3, ONNX_TENSOR_ELEMENT_DATA_TYPE_INT64) &&
        tensor(&in[2], box, 4*sizeof(float), (int64_t[]){1,1,4}, 3, FLOAT) &&
        tensor(&out[0], scores, 3*sizeof(float), (int64_t[]){1,1,3}, 3, FLOAT) &&
        tensor(&out[1], scores+3, sizeof(float), (int64_t[]){1,1,1}, 3, FLOAT) &&
        tensor(&out[2], masks, nm*sizeof(float), (int64_t[]){1,1,3,256,256}, 5, FLOAT);
    if (valid) {
        const OrtValue *feeds[] = {in[0],in[1],in[2],embedding[0],embedding[1],embedding[2]};
        valid = ok(ort->Run(decoder, NULL, inputs, feeds, 6, outputs, 3, out));
    }
    if (last || !valid) discard_image();
    for (int i = 0; i < 3; ++i) {
        if (in[i]) ort->ReleaseValue(in[i]);
        if (out[i]) ort->ReleaseValue(out[i]);
    }
    return valid;
}
