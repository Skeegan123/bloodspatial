// Optional shared library. Only this translation unit needs the ONNX Runtime SDK.
#include <limits.h>
#include <stdint.h>
#include <string.h>
#include <onnxruntime_c_api.h>

#if ORT_API_VERSION < 22 || defined(ORT_MINIMAL_BUILD)
#error "Segmentation requires the full ONNX Runtime C SDK 1.22 or newer"
#endif
#ifdef _WIN32
#define API __declspec(dllexport)
#else
#define API __attribute__((visibility("default")))
#endif

static const char *const input_name = "x";
static const char *const output_name = "save_infer_model/scale_0.tmp_0";
static const int64_t input_shape[] = {1, 3, 512, 512};
static const int64_t output_shape[] = {1, 150, 512, 512};

static const OrtApi *ort;
static OrtEnv *env;
static OrtSession *session;
static OrtAllocator *cpu;  // Borrowed default allocator.

static int ok(OrtStatus *status) {
    if (!status) return 1;
    ort->ReleaseStatus(status);
    return 0;
}

static int matches_tensor(const OrtTypeInfo *type, const int64_t shape[4]) {
    ONNXType kind;
    const OrtTensorTypeAndShapeInfo *tensor = NULL;
    ONNXTensorElementDataType element;
    size_t rank;
    int64_t dims[4];
    return ok(ort->GetOnnxTypeFromTypeInfo(type, &kind)) && kind == ONNX_TYPE_TENSOR &&
           ok(ort->CastTypeInfoToTensorInfo(type, &tensor)) && tensor &&
           ok(ort->GetTensorElementType(tensor, &element)) && element == ONNX_TENSOR_ELEMENT_DATA_TYPE_FLOAT &&
           ok(ort->GetDimensionsCount(tensor, &rank)) && rank == 4 &&
           ok(ort->GetDimensions(tensor, dims, 4)) && !memcmp(dims, shape, sizeof dims);
}

static int matches_model(void) {
    const OrtModelEditorApi *editor = ort->GetModelEditorApi();
    int opset;
    size_t count;
    char *input = NULL, *output = NULL;
    OrtTypeInfo *source = NULL, *target = NULL;
    int valid = editor && ok(editor->SessionGetOpsetForDomain(session, "", &opset)) && opset == 17 &&
        ok(ort->SessionGetInputCount(session, &count)) && count == 1 &&
        ok(ort->SessionGetOutputCount(session, &count)) && count == 1 &&
        ok(ort->SessionGetOverridableInitializerCount(session, &count)) && count == 0 &&
        ok(ort->SessionGetInputName(session, 0, cpu, &input)) && !strcmp(input, input_name) &&
        ok(ort->SessionGetOutputName(session, 0, cpu, &output)) && !strcmp(output, output_name) &&
        ok(ort->SessionGetInputTypeInfo(session, 0, &source)) && matches_tensor(source, input_shape) &&
        ok(ort->SessionGetOutputTypeInfo(session, 0, &target)) && matches_tensor(target, output_shape);
    if (source) ort->ReleaseTypeInfo(source);
    if (target) ort->ReleaseTypeInfo(target);
    if (input) cpu->Free(cpu, input);
    if (output) cpu->Free(cpu, output);
    return valid;
}

API int32_t bsfm_segment_close_v1(void) {
    if (session) ort->ReleaseSession(session);
    if (env) ort->ReleaseEnv(env);
    session = NULL;
    env = NULL;
    cpu = NULL;
    ort = NULL;
    return 1;
}

API int32_t bsfm_segment_open_v1(const uint8_t *model, size_t length, uint32_t threads) {
    if (session || !model || !length || length > INT_MAX || !threads || threads > 64) return 0;
    const OrtApiBase *base = OrtGetApiBase();
    ort = base ? base->GetApi(ORT_API_VERSION) : NULL;
    if (!ort) return 0;
    OrtSessionOptions *options = NULL;
    int valid = ok(ort->CreateEnv(ORT_LOGGING_LEVEL_ERROR, "bsfm", &env)) &&
        ok(ort->DisableTelemetryEvents(env)) &&
        ok(ort->CreateSessionOptions(&options)) &&
        ok(ort->SetIntraOpNumThreads(options, (int)threads)) &&
        ok(ort->CreateSessionFromArray(env, model, length, options, &session)) &&
        ok(ort->GetAllocatorWithDefaultOptions(&cpu)) && matches_model();
    if (options) ort->ReleaseSessionOptions(options);
    if (!valid) bsfm_segment_close_v1();
    return valid;
}

API int32_t bsfm_segment_run_v1(const float *input, size_t n, float *logits, size_t count) {
    if (!session || !input || n != 3*512*512 || !logits || count != 150*512*512) return 0;
    uintptr_t a = (uintptr_t)input, b = (uintptr_t)logits;
    if (a <= b ? b-a < n*sizeof(float) : a-b < count*sizeof(float)) return 0;

    // Run borrows both buffers synchronously. Prebind the 150 MiB output to avoid a copy.
    const OrtMemoryInfo *memory = cpu->Info(cpu);
    OrtValue *source = NULL, *target = NULL;
    int valid = ok(ort->CreateTensorWithDataAsOrtValue(memory, (void *)input, n*sizeof(float),
                    input_shape, 4, ONNX_TENSOR_ELEMENT_DATA_TYPE_FLOAT, &source)) &&
        ok(ort->CreateTensorWithDataAsOrtValue(memory, logits, count*sizeof(float),
                    output_shape, 4, ONNX_TENSOR_ELEMENT_DATA_TYPE_FLOAT, &target));
    if (valid) {
        const OrtValue *feed = source;
        OrtValue *result = target;
        void *data = NULL;
        valid = ok(ort->Run(session, NULL, &input_name, &feed, 1, &output_name, 1, &result)) &&
                result == target && ok(ort->GetTensorMutableData(result, &data)) && data == logits;
        if (result && result != target) ort->ReleaseValue(result);
    }
    if (source) ort->ReleaseValue(source);
    if (target) ort->ReleaseValue(target);
    return valid;
}
