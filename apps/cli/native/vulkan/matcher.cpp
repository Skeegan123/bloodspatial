// Optional plug-in. Compile separately, so non-Vulkan builds do not need
// an SDK or a loader. One context per CLI run, shared read-only pipelines,
// and three bounded sets of in-flight buffers for the Blood worker pool.
#include <vulkan/vulkan.h>
#include <algorithm>
#include <atomic>
#include <cstdio>
#include <cstring>
#include <memory>
#include <mutex>
#include <stdexcept>
#include <vector>
#include "shaders.h"

#ifdef _WIN32
#define API extern "C" __declspec(dllexport)
#else
#define API extern "C" __attribute__((visibility("default")))
#endif

namespace {
#define CHECK(expr) do { VkResult result = (expr); if (result != VK_SUCCESS) { \
    std::fprintf(stderr, "Vulkan %s failed (%d)\n", #expr, int(result)); return false; \
} } while (0)

bool extension(const std::vector<VkExtensionProperties>& list, const char *name) {
    for (const auto& entry : list)
        if (std::strcmp(entry.extensionName,name) == 0) return true;
    return false;
}

struct Buffer {
    VkBuffer handle{};
    VkDeviceMemory memory{};
    VkDeviceSize capacity{};
    void *mapping{};

    void reset(VkDevice device) {
        if (mapping) vkUnmapMemory(device,memory);
        vkDestroyBuffer(device,handle,nullptr);
        vkFreeMemory(device,memory,nullptr);
        *this = {};
    }

    bool reserve(VkDevice device, const VkPhysicalDeviceMemoryProperties& types, VkDeviceSize size, bool host) {
        if (capacity >= size) return true;
        reset(device);
        VkBufferCreateInfo info{VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO};
        info.size = (size + 65535) & ~VkDeviceSize(65535);
        info.usage = VK_BUFFER_USAGE_STORAGE_BUFFER_BIT |
                     (host ? VK_BUFFER_USAGE_TRANSFER_SRC_BIT : VK_BUFFER_USAGE_TRANSFER_DST_BIT);
        CHECK(vkCreateBuffer(device, &info, nullptr, &handle));
        VkMemoryRequirements req{};
        vkGetBufferMemoryRequirements(device,handle,&req);
        VkMemoryPropertyFlags wanted = host ? VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT |
            VK_MEMORY_PROPERTY_HOST_COHERENT_BIT : VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT;
        VkMemoryAllocateInfo alloc{VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO};
        alloc.allocationSize = req.size;
        uint32_t i = 0;
        while (i < types.memoryTypeCount &&
               (!(req.memoryTypeBits & (1u << i)) || (types.memoryTypes[i].propertyFlags & wanted) != wanted)) ++i;
        if (i == types.memoryTypeCount) return false;
        alloc.memoryTypeIndex = i;
        CHECK(vkAllocateMemory(device,&alloc,nullptr,&memory));
        CHECK(vkBindBufferMemory(device,handle,memory,0));
        if (host) CHECK(vkMapMemory(device,memory,0,VK_WHOLE_SIZE,0,&mapping));
        capacity = info.size;
        return true;
    }
};

struct Slot {
    std::mutex lock;
    VkCommandPool pool{};
    VkCommandBuffer commands{};
    VkDescriptorSet descriptors{};
    VkFence fence{};
    Buffer host, data;

    bool init(VkDevice device, uint32_t family, VkDescriptorPool sets, VkDescriptorSetLayout layout) {
        VkCommandPoolCreateInfo info{VK_STRUCTURE_TYPE_COMMAND_POOL_CREATE_INFO};
        info.queueFamilyIndex = family;
        CHECK(vkCreateCommandPool(device,&info,nullptr,&pool));
        VkCommandBufferAllocateInfo cmd{VK_STRUCTURE_TYPE_COMMAND_BUFFER_ALLOCATE_INFO};
        cmd.commandPool = pool;
        cmd.commandBufferCount = 1;
        CHECK(vkAllocateCommandBuffers(device,&cmd,&commands));
        VkDescriptorSetAllocateInfo set{VK_STRUCTURE_TYPE_DESCRIPTOR_SET_ALLOCATE_INFO};
        set.descriptorPool = sets;
        set.descriptorSetCount = 1;
        set.pSetLayouts = &layout;
        CHECK(vkAllocateDescriptorSets(device,&set,&descriptors));
        VkFenceCreateInfo f{VK_STRUCTURE_TYPE_FENCE_CREATE_INFO};
        CHECK(vkCreateFence(device,&f,nullptr,&fence));
        return true;
    }

    void reset(VkDevice device) {
        host.reset(device);
        data.reset(device);
        vkDestroyCommandPool(device,pool,nullptr);
        vkDestroyFence(device,fence,nullptr);
    }
};

struct Context {
    static constexpr unsigned depth = 3;
    VkInstance instance{};
    VkPhysicalDevice physical{};
    VkDevice device{};
    VkPhysicalDeviceMemoryProperties memory{};
    VkPhysicalDeviceLimits limits{};
    VkQueue queue{};
    std::mutex submission;
    uint32_t family{};
    VkDescriptorPool sets{};
    VkDescriptorSetLayout layout{};
    VkPipelineLayout pipelineLayout{};
    VkPipeline search{}, finish{};
    Slot slots[depth];
    std::atomic<unsigned> ticket{};

    ~Context() {
        if (device) {
            vkDeviceWaitIdle(device);
            for (auto& slot : slots) slot.reset(device);
            vkDestroyPipeline(device,finish,nullptr);
            vkDestroyPipeline(device,search,nullptr);
            vkDestroyPipelineLayout(device,pipelineLayout,nullptr);
            vkDestroyDescriptorPool(device,sets,nullptr);
            vkDestroyDescriptorSetLayout(device,layout,nullptr);
            vkDestroyDevice(device,nullptr);
        }
        if (instance) vkDestroyInstance(instance,nullptr);
    }

    bool choose() {
        uint32_t count = 0;
        CHECK(vkEnumeratePhysicalDevices(instance,&count,nullptr));
        std::vector<VkPhysicalDevice> devices(count);
        CHECK(vkEnumeratePhysicalDevices(instance,&count,devices.data()));
        int rank = 0;
        for (auto gpu : devices) {
            VkPhysicalDeviceProperties props{};
            vkGetPhysicalDeviceProperties(gpu,&props);
            // An explicit GPU run must not quietly benchmark a CPU driver.
            int score = props.deviceType == VK_PHYSICAL_DEVICE_TYPE_DISCRETE_GPU ? 3 :
                        props.deviceType == VK_PHYSICAL_DEVICE_TYPE_INTEGRATED_GPU ? 2 :
                        props.deviceType == VK_PHYSICAL_DEVICE_TYPE_VIRTUAL_GPU ? 1 : 0;
            if (score <= rank || props.apiVersion < VK_API_VERSION_1_1) continue;
            uint32_t n = 0;
            vkGetPhysicalDeviceQueueFamilyProperties(gpu,&n,nullptr);
            std::vector<VkQueueFamilyProperties> queues(n);
            vkGetPhysicalDeviceQueueFamilyProperties(gpu,&n,queues.data());
            for (uint32_t i = 0; i < n; ++i) {
                if (!(queues[i].queueFlags & VK_QUEUE_COMPUTE_BIT)) continue;
                physical = gpu;
                family = i;
                limits = props.limits;
                rank = score;
                break;
            }
        }
        return physical != VK_NULL_HANDLE;
    }

    bool pipeline(const uint32_t *code, size_t bytes, VkPipeline *out) {
        VkShaderModuleCreateInfo info{VK_STRUCTURE_TYPE_SHADER_MODULE_CREATE_INFO};
        info.codeSize = bytes;
        info.pCode = code;
        VkShaderModule module{};
        CHECK(vkCreateShaderModule(device,&info,nullptr,&module));
        VkComputePipelineCreateInfo compute{VK_STRUCTURE_TYPE_COMPUTE_PIPELINE_CREATE_INFO};
        compute.stage.sType = VK_STRUCTURE_TYPE_PIPELINE_SHADER_STAGE_CREATE_INFO;
        compute.stage.stage = VK_SHADER_STAGE_COMPUTE_BIT;
        compute.stage.module = module;
        compute.stage.pName = "main";
        compute.layout = pipelineLayout;
        VkResult created = vkCreateComputePipelines(device,VK_NULL_HANDLE,1,&compute,nullptr,out);
        vkDestroyShaderModule(device,module,nullptr);
        CHECK(created);
        return true;
    }

    bool init() {
        uint32_t count = 0;
        CHECK(vkEnumerateInstanceExtensionProperties(nullptr,&count,nullptr));
        std::vector<VkExtensionProperties> ext(count);
        CHECK(vkEnumerateInstanceExtensionProperties(nullptr,&count,ext.data()));
        VkApplicationInfo app{VK_STRUCTURE_TYPE_APPLICATION_INFO};
        app.pApplicationName = "Blood SfM";
        app.apiVersion = VK_API_VERSION_1_1;
        VkInstanceCreateInfo inst{VK_STRUCTURE_TYPE_INSTANCE_CREATE_INFO};
        inst.pApplicationInfo = &app;
        const char *portability = "VK_KHR_portability_enumeration";
        if (extension(ext,portability)) {
            inst.enabledExtensionCount = 1;
            inst.ppEnabledExtensionNames = &portability;
            inst.flags |= VK_INSTANCE_CREATE_ENUMERATE_PORTABILITY_BIT_KHR;
        }
        CHECK(vkCreateInstance(&inst,nullptr,&instance));
        if (!choose()) return false;
        vkGetPhysicalDeviceMemoryProperties(physical,&memory);
        CHECK(vkEnumerateDeviceExtensionProperties(physical,nullptr,&count,nullptr));
        ext.resize(count);
        CHECK(vkEnumerateDeviceExtensionProperties(physical,nullptr,&count,ext.data()));
        const char *subset = "VK_KHR_portability_subset";
        const float priority = 1.f;
        VkDeviceQueueCreateInfo q{VK_STRUCTURE_TYPE_DEVICE_QUEUE_CREATE_INFO};
        q.queueFamilyIndex = family;
        q.queueCount = 1;
        q.pQueuePriorities = &priority;
        VkDeviceCreateInfo dev{VK_STRUCTURE_TYPE_DEVICE_CREATE_INFO};
        dev.queueCreateInfoCount = 1;
        dev.pQueueCreateInfos = &q;
        if (extension(ext,subset)) {
            dev.enabledExtensionCount = 1;
            dev.ppEnabledExtensionNames = &subset;
        }
        CHECK(vkCreateDevice(physical,&dev,nullptr,&device));
        vkGetDeviceQueue(device,family,0,&queue);

        VkDescriptorSetLayoutBinding bindings[3]{};
        for (uint32_t i = 0; i < 3; ++i)
            bindings[i] = {i,VK_DESCRIPTOR_TYPE_STORAGE_BUFFER,1,VK_SHADER_STAGE_COMPUTE_BIT,nullptr};
        VkDescriptorSetLayoutCreateInfo desc{VK_STRUCTURE_TYPE_DESCRIPTOR_SET_LAYOUT_CREATE_INFO};
        desc.bindingCount = 3;
        desc.pBindings = bindings;
        CHECK(vkCreateDescriptorSetLayout(device,&desc,nullptr,&layout));
        VkDescriptorPoolSize size{VK_DESCRIPTOR_TYPE_STORAGE_BUFFER,3*depth};
        VkDescriptorPoolCreateInfo pool{VK_STRUCTURE_TYPE_DESCRIPTOR_POOL_CREATE_INFO};
        pool.maxSets = depth;
        pool.poolSizeCount = 1;
        pool.pPoolSizes = &size;
        CHECK(vkCreateDescriptorPool(device,&pool,nullptr,&sets));
        VkPushConstantRange shape{VK_SHADER_STAGE_COMPUTE_BIT,0,8};
        VkPipelineLayoutCreateInfo pl{VK_STRUCTURE_TYPE_PIPELINE_LAYOUT_CREATE_INFO};
        pl.setLayoutCount = 1;
        pl.pSetLayouts = &layout;
        pl.pushConstantRangeCount = 1;
        pl.pPushConstantRanges = &shape;
        CHECK(vkCreatePipelineLayout(device,&pl,nullptr,&pipelineLayout));
        if (!pipeline(searchCode,sizeof(searchCode),&search) || !pipeline(finishCode,sizeof(finishCode),&finish))
            return false;
        for (auto& slot : slots)
            if (!slot.init(device,family,sets,layout)) return false;
        return true;
    }

    bool match(const uint8_t *a, uint32_t na, const uint8_t *b, uint32_t nb, uint32_t *out) {
        Slot& slot = slots[ticket.fetch_add(1, std::memory_order_relaxed) % depth];
        std::lock_guard<std::mutex> guard(slot.lock);
        uint32_t nx = (na+31)/32, ny = (nb+31)/32;
        VkDeviceSize input = (na+nb)*128, output = (na+nb)*12;
        VkDeviceSize scratch = VkDeviceSize(nx)*ny*64*8;
        VkDeviceSize mask = limits.minStorageBufferOffsetAlignment-1;
        VkDeviceSize offset = (input+mask) & ~mask;
        if (scratch > limits.maxStorageBufferRange || input > limits.maxStorageBufferRange) return false;
        CHECK(vkResetCommandPool(device,slot.pool,0));
        CHECK(vkResetFences(device,1,&slot.fence));
        if (!slot.host.reserve(device,memory,input,true) ||
            !slot.data.reserve(device,memory,offset+scratch,false)) return false;
        std::memcpy(slot.host.mapping,a,na*128);
        std::memcpy(static_cast<uint8_t *>(slot.host.mapping)+na*128,b,nb*128);
        VkDescriptorBufferInfo buffers[] = {{slot.data.handle,0,input},
            {slot.data.handle,offset,scratch}, {slot.host.handle,0,output}};
        VkWriteDescriptorSet writes[3]{};
        for (uint32_t i = 0; i < 3; ++i) {
            writes[i].sType = VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET;
            writes[i].dstSet = slot.descriptors;
            writes[i].dstBinding = i;
            writes[i].descriptorCount = 1;
            writes[i].descriptorType = VK_DESCRIPTOR_TYPE_STORAGE_BUFFER;
            writes[i].pBufferInfo = &buffers[i];
        }
        vkUpdateDescriptorSets(device,3,writes,0,nullptr);
        auto cmd = slot.commands;
        VkCommandBufferBeginInfo begin{VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO};
        begin.flags = VK_COMMAND_BUFFER_USAGE_ONE_TIME_SUBMIT_BIT;
        CHECK(vkBeginCommandBuffer(cmd,&begin));
        auto barrier = [cmd](VkPipelineStageFlags src, VkAccessFlags write,
                             VkPipelineStageFlags dst, VkAccessFlags read) {
            VkMemoryBarrier m{VK_STRUCTURE_TYPE_MEMORY_BARRIER};
            m.srcAccessMask = write;
            m.dstAccessMask = read;
            vkCmdPipelineBarrier(cmd,src,dst,0,1,&m,0,nullptr,0,nullptr);
        };
        constexpr auto compute = VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT;
        // Read input once from mapped memory. The final kernel reuses
        // that memory for the much smaller result after the transfer.
        VkBufferCopy copy{0,0,input};
        vkCmdCopyBuffer(cmd,slot.host.handle,slot.data.handle,1,&copy);
        barrier(VK_PIPELINE_STAGE_TRANSFER_BIT,VK_ACCESS_TRANSFER_WRITE_BIT,compute,VK_ACCESS_SHADER_READ_BIT);
        uint32_t shape[2] = {na,nb};
        vkCmdBindDescriptorSets(cmd,VK_PIPELINE_BIND_POINT_COMPUTE,pipelineLayout,0,1,&slot.descriptors,0,nullptr);
        vkCmdPushConstants(cmd,pipelineLayout,VK_SHADER_STAGE_COMPUTE_BIT,0,sizeof(shape),shape);
        vkCmdBindPipeline(cmd,VK_PIPELINE_BIND_POINT_COMPUTE,search);
        vkCmdDispatch(cmd,nx,ny,1);
        barrier(compute,VK_ACCESS_SHADER_WRITE_BIT,compute,VK_ACCESS_SHADER_READ_BIT);
        vkCmdBindPipeline(cmd,VK_PIPELINE_BIND_POINT_COMPUTE,finish);
        vkCmdDispatch(cmd,(na+nb+63)/64,1,1);
        barrier(compute,VK_ACCESS_SHADER_WRITE_BIT,VK_PIPELINE_STAGE_HOST_BIT,VK_ACCESS_HOST_READ_BIT);
        CHECK(vkEndCommandBuffer(cmd));
        VkSubmitInfo submit{VK_STRUCTURE_TYPE_SUBMIT_INFO};
        submit.commandBufferCount = 1;
        submit.pCommandBuffers = &cmd;
        {
            std::lock_guard<std::mutex> lock(submission);
            CHECK(vkQueueSubmit(queue,1,&submit,slot.fence));
        }
        CHECK(vkWaitForFences(device,1,&slot.fence,VK_TRUE,UINT64_MAX));
        std::memcpy(out,slot.host.mapping,output);
        return true;
    }
};
Context& context() {
    // Repeated walk probes must keep the device that owns the mapped slots.
    // An unsuccessful initialization unwinds before another probe can retry.
    auto create = [] {
        auto next = std::make_unique<Context>();
        if (!next->init()) throw std::runtime_error("Vulkan matcher unavailable");
        return next;
    };
#ifdef _WIN32
    // The host keeps this DLL loaded for the process lifetime. Calling the
    // driver from a static destructor during DLL_PROCESS_DETACH can crash.
    // Let Windows reclaim the single context when the process exits.
    static Context* const instance = create().release();
#else
    static const auto instance = create();
#endif
    return *instance;
}
} // namespace

API int bsfm_vk_init_v1() {
    try { (void)context(); return 1; } catch (...) { return 0; }
}

API int bsfm_vk_nearest_v1(const uint8_t *a, size_t na, const uint8_t *b, size_t nb, uint32_t *out) {
    if (!a || !b || !out || na < 2 || nb < 2 || na > 16384 || nb > 16384) return 0;
    try { return context().match(a,uint32_t(na),b,uint32_t(nb),out); } catch (...) { return 0; }
}
