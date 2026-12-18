/*
 * vulkan-wsi — PlayOS raw Wayland/Vulkan 1.3 reference client (no raylib)
 *
 * Implements the PlayOS game-window contract (Sprint 56): fullscreen
 * xdg_toplevel, configure-driven swapchain, first-frame commit via
 * VK_KHR_wayland_surface, libplayos lifecycle/input/storage/logging, committed
 * SPIR-V shaders under resources/.
 *
 * SPDX-License-Identifier: MIT
 */
#define _POSIX_C_SOURCE 200809L

#include <wayland-client.h>
#define VK_USE_PLATFORM_WAYLAND_KHR 1
#include <vulkan/vulkan.h>

#include "xdg-shell-client-protocol.h"
#include <playos/playos.h>

#include <errno.h>
#include <signal.h>
#include <poll.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

#define MAX_FRAMES_IN_FLIGHT 2

typedef struct {
    struct wl_display    *display;
    struct wl_registry   *registry;
    struct wl_compositor *compositor;
    struct xdg_wm_base   *wm_base;
    struct wl_surface    *surface;
    struct xdg_surface   *xdg_surface;
    struct xdg_toplevel  *toplevel;

    int width;
    int height;
    int pending_width;
    int pending_height;
    int configured;
    int running;
    int backgrounded;
    int exit_code;

    VkInstance       instance;
    VkSurfaceKHR     surface_khr;
    VkPhysicalDevice phys;
    VkDevice         device;
    VkQueue          queue;
    uint32_t         queue_family;
    char             device_name[256];
    uint32_t         device_api_version;
    VkPhysicalDeviceProperties props;

    VkSwapchainKHR   swapchain;
    VkFormat         format;
    VkColorSpaceKHR  colorspace;
    VkExtent2D       extent;
    uint32_t         image_count;
    VkImage         *images;
    VkImageView     *views;
    VkFramebuffer   *framebuffers;
    VkRenderPass     render_pass;
    VkPipelineLayout pipeline_layout;
    VkPipeline       pipeline;

    VkCommandPool    command_pool;
    VkCommandBuffer  command_buffers[MAX_FRAMES_IN_FLIGHT];
    VkSemaphore      image_available[MAX_FRAMES_IN_FLIGHT];
    VkFence          in_flight[MAX_FRAMES_IN_FLIGHT];
    VkSemaphore     *render_finished;
    uint32_t         current_frame;

    unsigned long long start_ms;
    unsigned long long frames;
    float            tint;
    playos_button_mask_t prev_buttons;
    int have_prev_buttons;
} app_state;

static app_state g; /* single mutable state struct */

static volatile sig_atomic_t g_signal_stop = 0;

static void
handle_signal(int sig)
{
    (void)sig;
    g_signal_stop = 1;
}

static unsigned long long
now_ms(void)
{
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (unsigned long long)ts.tv_sec * 1000ULL +
           (unsigned long long)ts.tv_nsec / 1000000ULL;
}

static void
sleep_ms(unsigned long long ms)
{
    struct timespec ts;
    ts.tv_sec = (time_t)(ms / 1000ULL);
    ts.tv_nsec = (long)((ms % 1000ULL) * 1000000ULL);
    while (nanosleep(&ts, &ts) != 0 && errno == EINTR)
        ;
}

static const char *
lifecycle_name(PlayOSLifecycleEvent ev)
{
    switch (ev) {
    case PLAYOS_LIFECYCLE_FOREGROUND: return "FOREGROUND";
    case PLAYOS_LIFECYCLE_BACKGROUND: return "BACKGROUND";
    case PLAYOS_LIFECYCLE_SUSPEND:    return "SUSPEND";
    case PLAYOS_LIFECYCLE_RESUME:     return "RESUME";
    case PLAYOS_LIFECYCLE_TERMINATE:  return "TERMINATE";
    }
    return "UNKNOWN";
}

static void
handle_lifecycle(void)
{
    PlayOSLifecycleEvent ev;

    for (;;) {
        int r = playos_lifecycle_poll(&ev);
        if (r != 1)
            break;
        PLAYOS_LOG_I("lifecycle", "event: %s", lifecycle_name(ev));
        switch (ev) {
        case PLAYOS_LIFECYCLE_FOREGROUND:
        case PLAYOS_LIFECYCLE_RESUME:
            g.backgrounded = 0;
            break;
        case PLAYOS_LIFECYCLE_BACKGROUND:
        case PLAYOS_LIFECYCLE_SUSPEND:
            g.backgrounded = 1;
            break;
        case PLAYOS_LIFECYCLE_TERMINATE:
            g.running = 0;
            break;
        }
    }
}

static void
handle_input(void)
{
    PlayOSControllerState cs;
    playos_button_mask_t now;

    if (!playos_input_controller_connected() ||
        playos_input_get_controller_state(&cs) != 0) {
        g.have_prev_buttons = 0;
        return;
    }
    now = cs.buttons;
    if (g.have_prev_buttons) {
        playos_button_mask_t pressed = now & ~g.prev_buttons;
        if (pressed & PLAYOS_BUTTON_EAST) {
            PLAYOS_LOG_I("input", "B pressed -> exiting");
            g.running = 0;
        }
        if (pressed & PLAYOS_BUTTON_SOUTH) {
            g.tint = g.tint > 0.5f ? 0.0f : 1.0f;
            PLAYOS_LOG_I("input", "A pressed -> tint %.1f", g.tint);
        }
    }
    g.prev_buttons = now;
    g.have_prev_buttons = 1;
}

/* ── Wayland listeners ──────────────────────────────────────────────── */

static void
wm_base_handle_ping(void *data, struct xdg_wm_base *wm_base, uint32_t serial)
{
    (void)data;
    xdg_wm_base_pong(wm_base, serial);
}

static const struct xdg_wm_base_listener wm_base_listener = {
    .ping = wm_base_handle_ping,
};

static void
registry_handle_global(void *data, struct wl_registry *registry,
                       uint32_t name, const char *interface, uint32_t version)
{
    (void)data;

    if (strcmp(interface, wl_compositor_interface.name) == 0) {
        uint32_t ver = version < 4 ? version : 4;
        g.compositor = wl_registry_bind(registry, name,
                                        &wl_compositor_interface, ver);
    } else if (strcmp(interface, xdg_wm_base_interface.name) == 0) {
        g.wm_base = wl_registry_bind(registry, name,
                                     &xdg_wm_base_interface, 1);
        xdg_wm_base_add_listener(g.wm_base, &wm_base_listener, NULL);
    }
}

static void
registry_handle_global_remove(void *data, struct wl_registry *registry,
                              uint32_t name)
{
    (void)data;
    (void)registry;
    (void)name;
}

static const struct wl_registry_listener registry_listener = {
    .global = registry_handle_global,
    .global_remove = registry_handle_global_remove,
};

static void
xdg_surface_handle_configure(void *data, struct xdg_surface *xdg_surface,
                             uint32_t serial)
{
    (void)data;
    xdg_surface_ack_configure(xdg_surface, serial);
    g.configured = 1;
}

static const struct xdg_surface_listener xdg_surface_listener = {
    .configure = xdg_surface_handle_configure,
};

static void
xdg_toplevel_handle_configure(void *data, struct xdg_toplevel *toplevel,
                              int32_t width, int32_t height,
                              struct wl_array *states)
{
    (void)data;
    (void)toplevel;
    (void)states;
    if (width > 0 && height > 0) {
        g.pending_width = width;
        g.pending_height = height;
        g.configured = 1;
    }
}

static void
xdg_toplevel_handle_close(void *data, struct xdg_toplevel *toplevel)
{
    (void)data;
    (void)toplevel;
    PLAYOS_LOG_I("window", "close requested");
    g.running = 0;
}

static void
xdg_toplevel_handle_configure_bounds(void *data, struct xdg_toplevel *toplevel,
                                     int32_t width, int32_t height)
{
    (void)data;
    (void)toplevel;
    (void)width;
    (void)height;
}

static const struct xdg_toplevel_listener xdg_toplevel_listener = {
    .configure = xdg_toplevel_handle_configure,
    .close = xdg_toplevel_handle_close,
    .configure_bounds = xdg_toplevel_handle_configure_bounds,
};

static int
init_wayland(void)
{
    const char *display_name = getenv("WAYLAND_DISPLAY");
    if (!display_name || !display_name[0])
        display_name = "playos-0";

    g.display = wl_display_connect(display_name);
    if (!g.display) {
        fprintf(stderr, "vulkan-wsi: wl_display_connect(%s) failed\n",
                display_name);
        return -1;
    }
    g.registry = wl_display_get_registry(g.display);
    wl_registry_add_listener(g.registry, &registry_listener, NULL);
    wl_display_roundtrip(g.display);
    if (!g.compositor || !g.wm_base) {
        fprintf(stderr, "vulkan-wsi: required Wayland globals missing\n");
        return -1;
    }
    g.surface = wl_compositor_create_surface(g.compositor);
    if (!g.surface)
        return -1;
    g.xdg_surface = xdg_wm_base_get_xdg_surface(g.wm_base, g.surface);
    if (!g.xdg_surface)
        return -1;
    xdg_surface_add_listener(g.xdg_surface, &xdg_surface_listener, NULL);
    g.toplevel = xdg_surface_get_toplevel(g.xdg_surface);
    if (!g.toplevel)
        return -1;
    xdg_toplevel_add_listener(g.toplevel, &xdg_toplevel_listener, NULL);
    xdg_toplevel_set_title(g.toplevel, "Vulkan WSI Demo");
    {
        const char *game_id = getenv("PLAYOS_GAME_ID");
        xdg_toplevel_set_app_id(g.toplevel,
                                (game_id && game_id[0]) ? game_id : "vulkan-wsi");
    }
    xdg_toplevel_set_fullscreen(g.toplevel, NULL);
    wl_surface_commit(g.surface);
    wl_display_roundtrip(g.display);
    if (!g.configured)
        wl_display_roundtrip(g.display);

    g.width = g.pending_width > 0 ? g.pending_width : 1280;
    g.height = g.pending_height > 0 ? g.pending_height : 720;
    if (g.width <= 0 || g.height <= 0) {
        g.width = 1280;
        g.height = 720;
    }
    return 0;
}

/* ── Vulkan setup ───────────────────────────────────────────────────── */

static int
init_vulkan_instance(void)
{
    uint32_t ext_count = 0;
    VkExtensionProperties *exts;
    int have_surface = 0, have_wayland = 0;
    const char *enable_exts[2] = { "VK_KHR_surface", "VK_KHR_wayland_surface" };
    VkApplicationInfo app;
    VkInstanceCreateInfo ici;
    VkResult res;
    uint32_t i;

    res = vkEnumerateInstanceExtensionProperties(NULL, &ext_count, NULL);
    if (res != VK_SUCCESS || ext_count == 0) {
        fprintf(stderr, "vulkan-wsi: enumerate instance extensions failed (%d)\n",
                (int)res);
        return -1;
    }
    exts = calloc(ext_count, sizeof(*exts));
    if (!exts)
        return -1;
    if (vkEnumerateInstanceExtensionProperties(NULL, &ext_count, exts) != VK_SUCCESS) {
        free(exts);
        return -1;
    }
    for (i = 0; i < ext_count; i++) {
        if (strcmp(exts[i].extensionName, "VK_KHR_surface") == 0)
            have_surface = 1;
        if (strcmp(exts[i].extensionName, "VK_KHR_wayland_surface") == 0)
            have_wayland = 1;
    }
    free(exts);
    if (!have_surface || !have_wayland) {
        fprintf(stderr, "vulkan-wsi: missing VK_KHR_surface/VK_KHR_wayland_surface\n");
        return -1;
    }

    memset(&app, 0, sizeof(app));
    app.sType = VK_STRUCTURE_TYPE_APPLICATION_INFO;
    app.pApplicationName = "vulkan-wsi";
    app.applicationVersion = VK_MAKE_VERSION(1, 0, 0);
    app.pEngineName = "playos";
    app.engineVersion = VK_MAKE_VERSION(1, 0, 0);
    app.apiVersion = VK_API_VERSION_1_3;

    memset(&ici, 0, sizeof(ici));
    ici.sType = VK_STRUCTURE_TYPE_INSTANCE_CREATE_INFO;
    ici.pApplicationInfo = &app;
    ici.enabledExtensionCount = 2;
    ici.ppEnabledExtensionNames = enable_exts;

    res = vkCreateInstance(&ici, NULL, &g.instance);
    if (res != VK_SUCCESS) {
        fprintf(stderr, "vulkan-wsi: vkCreateInstance failed (%d)\n", (int)res);
        return -1;
    }

    {
        VkWaylandSurfaceCreateInfoKHR sci;
        memset(&sci, 0, sizeof(sci));
        sci.sType = VK_STRUCTURE_TYPE_WAYLAND_SURFACE_CREATE_INFO_KHR;
        sci.display = g.display;
        sci.surface = g.surface;
        res = vkCreateWaylandSurfaceKHR(g.instance, &sci, NULL, &g.surface_khr);
        if (res != VK_SUCCESS) {
            fprintf(stderr, "vulkan-wsi: vkCreateWaylandSurfaceKHR failed (%d)\n",
                    (int)res);
            return -1;
        }
    }
    return 0;
}

static int
pick_physical_device(void)
{
    uint32_t count = 0, i;
    VkPhysicalDevice *devs;
    VkResult res;

    res = vkEnumeratePhysicalDevices(g.instance, &count, NULL);
    if (res != VK_SUCCESS || count == 0) {
        fprintf(stderr, "vulkan-wsi: no Vulkan physical devices (%d)\n", (int)res);
        return -1;
    }
    devs = calloc(count, sizeof(*devs));
    if (!devs)
        return -1;
    if (vkEnumeratePhysicalDevices(g.instance, &count, devs) != VK_SUCCESS) {
        free(devs);
        return -1;
    }

    for (i = 0; i < count; i++) {
        VkPhysicalDeviceProperties props;
        uint32_t qcount = 0, j;
        VkQueueFamilyProperties *qprops;
        int has_gfx_present = 0;
        uint32_t dext_count = 0;
        VkExtensionProperties *dexts;
        int has_swapchain = 0;

        memset(&props, 0, sizeof(props));
        vkGetPhysicalDeviceProperties(devs[i], &props);
        if (props.apiVersion < VK_API_VERSION_1_3)
            continue;

        vkGetPhysicalDeviceQueueFamilyProperties(devs[i], &qcount, NULL);
        qprops = calloc(qcount, sizeof(*qprops));
        if (!qprops)
            continue;
        vkGetPhysicalDeviceQueueFamilyProperties(devs[i], &qcount, qprops);
        for (j = 0; j < qcount; j++) {
            VkBool32 present = VK_FALSE;
            if ((qprops[j].queueFlags & VK_QUEUE_GRAPHICS_BIT) &&
                vkGetPhysicalDeviceSurfaceSupportKHR(devs[i], j, g.surface_khr,
                                                     &present) == VK_SUCCESS &&
                present) {
                has_gfx_present = 1;
                g.queue_family = j;
                break;
            }
        }
        free(qprops);

        if (!has_gfx_present)
            continue;
        if (vkEnumerateDeviceExtensionProperties(devs[i], NULL, &dext_count, NULL) ==
            VK_SUCCESS && dext_count > 0) {
            dexts = calloc(dext_count, sizeof(*dexts));
            if (dexts) {
                if (vkEnumerateDeviceExtensionProperties(devs[i], NULL, &dext_count,
                                                         dexts) == VK_SUCCESS) {
                    for (j = 0; j < dext_count; j++)
                        if (strcmp(dexts[j].extensionName, "VK_KHR_swapchain") == 0)
                            has_swapchain = 1;
                }
                free(dexts);
            }
        }
        if (!has_swapchain)
            continue;

        g.phys = devs[i];
        g.props = props;
        snprintf(g.device_name, sizeof(g.device_name), "%s", props.deviceName);
        g.device_api_version = props.apiVersion;
        break;
    }
    free(devs);
    if (g.phys == VK_NULL_HANDLE) {
        fprintf(stderr, "vulkan-wsi: no device with Vulkan >=1.3, "
                "graphics/present queue and VK_KHR_swapchain\n");
        return -1;
    }
    return 0;
}

static int
create_logical_device(void)
{
    const char *enable_exts[1] = { "VK_KHR_swapchain" };
    float priority = 1.0f;
    VkDeviceQueueCreateInfo qci;
    VkDeviceCreateInfo dci;
    VkResult res;

    memset(&qci, 0, sizeof(qci));
    qci.sType = VK_STRUCTURE_TYPE_DEVICE_QUEUE_CREATE_INFO;
    qci.queueFamilyIndex = g.queue_family;
    qci.queueCount = 1;
    qci.pQueuePriorities = &priority;

    memset(&dci, 0, sizeof(dci));
    dci.sType = VK_STRUCTURE_TYPE_DEVICE_CREATE_INFO;
    dci.queueCreateInfoCount = 1;
    dci.pQueueCreateInfos = &qci;
    dci.enabledExtensionCount = 1;
    dci.ppEnabledExtensionNames = enable_exts;

    res = vkCreateDevice(g.phys, &dci, NULL, &g.device);
    if (res != VK_SUCCESS) {
        fprintf(stderr, "vulkan-wsi: vkCreateDevice failed (%d)\n", (int)res);
        return -1;
    }
    vkGetDeviceQueue(g.device, g.queue_family, 0, &g.queue);

    fprintf(stderr, "WINDOW: API=VULKAN VERSION=%u.%u.%u RENDERER=%s\n",
            VK_VERSION_MAJOR(g.device_api_version),
            VK_VERSION_MINOR(g.device_api_version),
            VK_VERSION_PATCH(g.device_api_version),
            g.device_name);
    fflush(stderr);
    return 0;
}

static int
create_render_pass(void)
{
    VkAttachmentDescription color;
    VkAttachmentReference ref;
    VkSubpassDescription subpass;
    VkSubpassDependency dep;
    VkRenderPassCreateInfo rpci;
    VkResult res;

    memset(&color, 0, sizeof(color));
    color.format = g.format;
    color.samples = VK_SAMPLE_COUNT_1_BIT;
    color.loadOp = VK_ATTACHMENT_LOAD_OP_CLEAR;
    color.storeOp = VK_ATTACHMENT_STORE_OP_STORE;
    color.stencilLoadOp = VK_ATTACHMENT_LOAD_OP_DONT_CARE;
    color.stencilStoreOp = VK_ATTACHMENT_STORE_OP_DONT_CARE;
    color.initialLayout = VK_IMAGE_LAYOUT_UNDEFINED;
    color.finalLayout = VK_IMAGE_LAYOUT_PRESENT_SRC_KHR;

    memset(&ref, 0, sizeof(ref));
    ref.attachment = 0;
    ref.layout = VK_IMAGE_LAYOUT_COLOR_ATTACHMENT_OPTIMAL;

    memset(&subpass, 0, sizeof(subpass));
    subpass.pipelineBindPoint = VK_PIPELINE_BIND_POINT_GRAPHICS;
    subpass.colorAttachmentCount = 1;
    subpass.pColorAttachments = &ref;

    memset(&dep, 0, sizeof(dep));
    dep.srcSubpass = VK_SUBPASS_EXTERNAL;
    dep.dstSubpass = 0;
    dep.srcStageMask = VK_PIPELINE_STAGE_COLOR_ATTACHMENT_OUTPUT_BIT;
    dep.dstStageMask = VK_PIPELINE_STAGE_COLOR_ATTACHMENT_OUTPUT_BIT;
    dep.dstAccessMask = VK_ACCESS_COLOR_ATTACHMENT_WRITE_BIT;

    memset(&rpci, 0, sizeof(rpci));
    rpci.sType = VK_STRUCTURE_TYPE_RENDER_PASS_CREATE_INFO;
    rpci.attachmentCount = 1;
    rpci.pAttachments = &color;
    rpci.subpassCount = 1;
    rpci.pSubpasses = &subpass;
    rpci.dependencyCount = 1;
    rpci.pDependencies = &dep;

    res = vkCreateRenderPass(g.device, &rpci, NULL, &g.render_pass);
    if (res != VK_SUCCESS) {
        fprintf(stderr, "vulkan-wsi: vkCreateRenderPass failed (%d)\n", (int)res);
        return -1;
    }
    return 0;
}

static int
load_spirv(const char *path, VkShaderModule *out)
{
    FILE *f = fopen(path, "rb");
    long sz;
    uint32_t *code;
    VkShaderModuleCreateInfo sci;
    VkResult res;

    if (!f) {
        fprintf(stderr, "vulkan-wsi: cannot open %s: %s\n", path,
                strerror(errno));
        return -1;
    }
    if (fseek(f, 0, SEEK_END) != 0) {
        fclose(f);
        return -1;
    }
    sz = ftell(f);
    if (sz <= 0 || (sz % 4) != 0 || sz > (4L << 20)) {
        fclose(f);
        return -1;
    }
    rewind(f);
    code = malloc((size_t)sz);
    if (!code) {
        fclose(f);
        return -1;
    }
    if (fread(code, 1, (size_t)sz, f) != (size_t)sz) {
        free(code);
        fclose(f);
        return -1;
    }
    fclose(f);

    memset(&sci, 0, sizeof(sci));
    sci.sType = VK_STRUCTURE_TYPE_SHADER_MODULE_CREATE_INFO;
    sci.codeSize = (size_t)sz;
    sci.pCode = code;
    res = vkCreateShaderModule(g.device, &sci, NULL, out);
    free(code);
    if (res != VK_SUCCESS) {
        fprintf(stderr, "vulkan-wsi: vkCreateShaderModule failed (%d)\n",
                (int)res);
        return -1;
    }
    return 0;
}

static int
create_pipeline(void)
{
    VkShaderModule vs = VK_NULL_HANDLE, fs = VK_NULL_HANDLE;
    VkPipelineShaderStageCreateInfo stages[2];
    VkPipelineVertexInputStateCreateInfo vi;
    VkPipelineInputAssemblyStateCreateInfo ia;
    VkPipelineViewportStateCreateInfo vp;
    VkPipelineRasterizationStateCreateInfo rs;
    VkPipelineMultisampleStateCreateInfo ms;
    VkPipelineColorBlendAttachmentState cba;
    VkPipelineColorBlendStateCreateInfo cb;
    VkDynamicState dyn_states[2] = { VK_DYNAMIC_STATE_VIEWPORT,
                                     VK_DYNAMIC_STATE_SCISSOR };
    VkPipelineDynamicStateCreateInfo dyn;
    VkPushConstantRange pcr;
    VkPipelineLayoutCreateInfo lci;
    VkGraphicsPipelineCreateInfo pci;
    VkResult res;

    if (load_spirv("resources/tri.vert.spv", &vs) != 0 ||
        load_spirv("resources/tri.frag.spv", &fs) != 0) {
        if (vs) vkDestroyShaderModule(g.device, vs, NULL);
        if (fs) vkDestroyShaderModule(g.device, fs, NULL);
        return -1;
    }

    memset(stages, 0, sizeof(stages));
    stages[0].sType = VK_STRUCTURE_TYPE_PIPELINE_SHADER_STAGE_CREATE_INFO;
    stages[0].stage = VK_SHADER_STAGE_VERTEX_BIT;
    stages[0].module = vs;
    stages[0].pName = "main";
    stages[1].sType = VK_STRUCTURE_TYPE_PIPELINE_SHADER_STAGE_CREATE_INFO;
    stages[1].stage = VK_SHADER_STAGE_FRAGMENT_BIT;
    stages[1].module = fs;
    stages[1].pName = "main";

    memset(&pcr, 0, sizeof(pcr));
    pcr.stageFlags = VK_SHADER_STAGE_VERTEX_BIT | VK_SHADER_STAGE_FRAGMENT_BIT;
    pcr.offset = 0;
    pcr.size = sizeof(float) * 2;

    memset(&lci, 0, sizeof(lci));
    lci.sType = VK_STRUCTURE_TYPE_PIPELINE_LAYOUT_CREATE_INFO;
    lci.pushConstantRangeCount = 1;
    lci.pPushConstantRanges = &pcr;
    res = vkCreatePipelineLayout(g.device, &lci, NULL, &g.pipeline_layout);
    if (res != VK_SUCCESS) {
        fprintf(stderr, "vulkan-wsi: vkCreatePipelineLayout failed (%d)\n",
                (int)res);
        vkDestroyShaderModule(g.device, vs, NULL);
        vkDestroyShaderModule(g.device, fs, NULL);
        return -1;
    }

    memset(&vi, 0, sizeof(vi));
    vi.sType = VK_STRUCTURE_TYPE_PIPELINE_VERTEX_INPUT_STATE_CREATE_INFO;
    memset(&ia, 0, sizeof(ia));
    ia.sType = VK_STRUCTURE_TYPE_PIPELINE_INPUT_ASSEMBLY_STATE_CREATE_INFO;
    ia.topology = VK_PRIMITIVE_TOPOLOGY_TRIANGLE_LIST;

    memset(&vp, 0, sizeof(vp));
    vp.sType = VK_STRUCTURE_TYPE_PIPELINE_VIEWPORT_STATE_CREATE_INFO;
    vp.viewportCount = 1;
    vp.scissorCount = 1;

    memset(&rs, 0, sizeof(rs));
    rs.sType = VK_STRUCTURE_TYPE_PIPELINE_RASTERIZATION_STATE_CREATE_INFO;
    rs.polygonMode = VK_POLYGON_MODE_FILL;
    rs.cullMode = VK_CULL_MODE_NONE;
    rs.frontFace = VK_FRONT_FACE_COUNTER_CLOCKWISE;
    rs.lineWidth = 1.0f;

    memset(&ms, 0, sizeof(ms));
    ms.sType = VK_STRUCTURE_TYPE_PIPELINE_MULTISAMPLE_STATE_CREATE_INFO;
    ms.rasterizationSamples = VK_SAMPLE_COUNT_1_BIT;

    memset(&cba, 0, sizeof(cba));
    cba.colorWriteMask = VK_COLOR_COMPONENT_R_BIT | VK_COLOR_COMPONENT_G_BIT |
                         VK_COLOR_COMPONENT_B_BIT | VK_COLOR_COMPONENT_A_BIT;
    cba.blendEnable = VK_FALSE;

    memset(&cb, 0, sizeof(cb));
    cb.sType = VK_STRUCTURE_TYPE_PIPELINE_COLOR_BLEND_STATE_CREATE_INFO;
    cb.attachmentCount = 1;
    cb.pAttachments = &cba;

    memset(&dyn, 0, sizeof(dyn));
    dyn.sType = VK_STRUCTURE_TYPE_PIPELINE_DYNAMIC_STATE_CREATE_INFO;
    dyn.dynamicStateCount = 2;
    dyn.pDynamicStates = dyn_states;

    memset(&pci, 0, sizeof(pci));
    pci.sType = VK_STRUCTURE_TYPE_GRAPHICS_PIPELINE_CREATE_INFO;
    pci.stageCount = 2;
    pci.pStages = stages;
    pci.pVertexInputState = &vi;
    pci.pInputAssemblyState = &ia;
    pci.pViewportState = &vp;
    pci.pRasterizationState = &rs;
    pci.pMultisampleState = &ms;
    pci.pColorBlendState = &cb;
    pci.pDynamicState = &dyn;
    pci.layout = g.pipeline_layout;
    pci.renderPass = g.render_pass;
    pci.subpass = 0;

    res = vkCreateGraphicsPipelines(g.device, VK_NULL_HANDLE, 1, &pci, NULL,
                                    &g.pipeline);
    vkDestroyShaderModule(g.device, vs, NULL);
    vkDestroyShaderModule(g.device, fs, NULL);
    if (res != VK_SUCCESS) {
        fprintf(stderr, "vulkan-wsi: vkCreateGraphicsPipelines failed (%d)\n",
                (int)res);
        return -1;
    }
    return 0;
}

static void
destroy_swapchain(void)
{
    uint32_t i;

    if (!g.device)
        return;
    vkDeviceWaitIdle(g.device);
    if (g.framebuffers) {
        for (i = 0; i < g.image_count; i++)
            if (g.framebuffers[i])
                vkDestroyFramebuffer(g.device, g.framebuffers[i], NULL);
        free(g.framebuffers);
        g.framebuffers = NULL;
    }
    if (g.views) {
        for (i = 0; i < g.image_count; i++)
            if (g.views[i])
                vkDestroyImageView(g.device, g.views[i], NULL);
        free(g.views);
        g.views = NULL;
    }
    free(g.images);
    g.images = NULL;
    if (g.render_finished) {
        for (i = 0; i < g.image_count; i++)
            if (g.render_finished[i])
                vkDestroySemaphore(g.device, g.render_finished[i], NULL);
        free(g.render_finished);
        g.render_finished = NULL;
    }
    if (g.pipeline != VK_NULL_HANDLE) {
        vkDestroyPipeline(g.device, g.pipeline, NULL);
        g.pipeline = VK_NULL_HANDLE;
    }
    if (g.pipeline_layout != VK_NULL_HANDLE) {
        vkDestroyPipelineLayout(g.device, g.pipeline_layout, NULL);
        g.pipeline_layout = VK_NULL_HANDLE;
    }
    if (g.render_pass != VK_NULL_HANDLE) {
        vkDestroyRenderPass(g.device, g.render_pass, NULL);
        g.render_pass = VK_NULL_HANDLE;
    }
    if (g.swapchain != VK_NULL_HANDLE) {
        vkDestroySwapchainKHR(g.device, g.swapchain, NULL);
        g.swapchain = VK_NULL_HANDLE;
    }
    g.image_count = 0;
}

static int
create_swapchain(void)
{
    VkSurfaceCapabilitiesKHR caps;
    VkFormat chosen_format = VK_FORMAT_B8G8R8A8_UNORM;
    VkColorSpaceKHR chosen_cs = VK_COLOR_SPACE_SRGB_NONLINEAR_KHR;
    VkPresentModeKHR chosen_pm = VK_PRESENT_MODE_FIFO_KHR;
    uint32_t fmt_count = 0, pm_count = 0, i;
    VkSurfaceFormatKHR *fmts = NULL;
    VkPresentModeKHR *pms = NULL;
    VkExtent2D extent;
    uint32_t image_count;
    VkCompositeAlphaFlagBitsKHR alpha = VK_COMPOSITE_ALPHA_OPAQUE_BIT_KHR;
    VkSwapchainCreateInfoKHR sci;
    VkImageViewCreateInfo vci;
    VkFramebufferCreateInfo fci;
    VkResult res;

    if (vkGetPhysicalDeviceSurfaceCapabilitiesKHR(g.phys, g.surface_khr, &caps) !=
        VK_SUCCESS) {
        fprintf(stderr, "vulkan-wsi: surface capabilities failed\n");
        return -1;
    }
    vkGetPhysicalDeviceSurfaceFormatsKHR(g.phys, g.surface_khr, &fmt_count, NULL);
    if (fmt_count == 0) {
        fprintf(stderr, "vulkan-wsi: no surface formats\n");
        return -1;
    }
    fmts = calloc(fmt_count, sizeof(*fmts));
    if (!fmts)
        return -1;
    vkGetPhysicalDeviceSurfaceFormatsKHR(g.phys, g.surface_khr, &fmt_count, fmts);
    chosen_format = fmts[0].format;
    chosen_cs = fmts[0].colorSpace;
    for (i = 0; i < fmt_count; i++) {
        if (fmts[i].format == VK_FORMAT_B8G8R8A8_UNORM) {
            chosen_format = fmts[i].format;
            chosen_cs = fmts[i].colorSpace;
            break;
        }
        if (fmts[i].format == VK_FORMAT_B8G8R8A8_SRGB) {
            chosen_format = fmts[i].format;
            chosen_cs = fmts[i].colorSpace;
            break;
        }
    }
    free(fmts);

    vkGetPhysicalDeviceSurfacePresentModesKHR(g.phys, g.surface_khr, &pm_count, NULL);
    if (pm_count > 0) {
        pms = calloc(pm_count, sizeof(*pms));
        if (pms) {
            if (vkGetPhysicalDeviceSurfacePresentModesKHR(g.phys, g.surface_khr,
                                                          &pm_count, pms) == VK_SUCCESS) {
                for (i = 0; i < pm_count; i++) {
                    if (pms[i] == VK_PRESENT_MODE_FIFO_KHR) {
                        chosen_pm = VK_PRESENT_MODE_FIFO_KHR;
                        break;
                    }
                    if (pms[i] == VK_PRESENT_MODE_MAILBOX_KHR)
                        chosen_pm = VK_PRESENT_MODE_MAILBOX_KHR;
                }
            }
            free(pms);
        }
    }

    if (caps.currentExtent.width != 0xFFFFFFFFu &&
        caps.currentExtent.width != 0 && caps.currentExtent.height != 0) {
        extent = caps.currentExtent;
    } else {
        extent.width = (uint32_t)g.width;
        extent.height = (uint32_t)g.height;
        if (extent.width < caps.minImageExtent.width)
            extent.width = caps.minImageExtent.width;
        if (extent.width > caps.maxImageExtent.width)
            extent.width = caps.maxImageExtent.width;
        if (extent.height < caps.minImageExtent.height)
            extent.height = caps.minImageExtent.height;
        if (extent.height > caps.maxImageExtent.height)
            extent.height = caps.maxImageExtent.height;
    }

    image_count = caps.minImageCount + 1;
    if (caps.maxImageCount > 0 && image_count > caps.maxImageCount)
        image_count = caps.maxImageCount;

    if (!(caps.supportedCompositeAlpha & VK_COMPOSITE_ALPHA_OPAQUE_BIT_KHR)) {
        if (caps.supportedCompositeAlpha & VK_COMPOSITE_ALPHA_PRE_MULTIPLIED_BIT_KHR)
            alpha = VK_COMPOSITE_ALPHA_PRE_MULTIPLIED_BIT_KHR;
        else if (caps.supportedCompositeAlpha & VK_COMPOSITE_ALPHA_POST_MULTIPLIED_BIT_KHR)
            alpha = VK_COMPOSITE_ALPHA_POST_MULTIPLIED_BIT_KHR;
        else
            alpha = VK_COMPOSITE_ALPHA_INHERIT_BIT_KHR;
    }

    memset(&sci, 0, sizeof(sci));
    sci.sType = VK_STRUCTURE_TYPE_SWAPCHAIN_CREATE_INFO_KHR;
    sci.surface = g.surface_khr;
    sci.minImageCount = image_count;
    sci.imageFormat = chosen_format;
    sci.imageColorSpace = chosen_cs;
    sci.imageExtent = extent;
    sci.imageArrayLayers = 1;
    sci.imageUsage = VK_IMAGE_USAGE_COLOR_ATTACHMENT_BIT;
    sci.imageSharingMode = VK_SHARING_MODE_EXCLUSIVE;
    sci.preTransform = caps.currentTransform;
    sci.compositeAlpha = alpha;
    sci.presentMode = chosen_pm;
    sci.clipped = VK_TRUE;
    sci.oldSwapchain = VK_NULL_HANDLE;

    res = vkCreateSwapchainKHR(g.device, &sci, NULL, &g.swapchain);
    if (res != VK_SUCCESS) {
        fprintf(stderr, "vulkan-wsi: vkCreateSwapchainKHR failed (%d)\n",
                (int)res);
        return -1;
    }
    g.format = chosen_format;
    g.colorspace = chosen_cs;
    g.extent = extent;
    g.width = (int)extent.width;
    g.height = (int)extent.height;

    if (vkGetSwapchainImagesKHR(g.device, g.swapchain, &g.image_count, NULL) !=
        VK_SUCCESS || g.image_count == 0) {
        fprintf(stderr, "vulkan-wsi: swapchain images unavailable\n");
        return -1;
    }
    g.images = calloc(g.image_count, sizeof(*g.images));
    g.views = calloc(g.image_count, sizeof(*g.views));
    g.framebuffers = calloc(g.image_count, sizeof(*g.framebuffers));
    g.render_finished = calloc(g.image_count, sizeof(*g.render_finished));
    if (!g.images || !g.views || !g.framebuffers || !g.render_finished)
        return -1;
    if (vkGetSwapchainImagesKHR(g.device, g.swapchain, &g.image_count, g.images) !=
        VK_SUCCESS) {
        fprintf(stderr, "vulkan-wsi: vkGetSwapchainImagesKHR failed\n");
        return -1;
    }

    for (i = 0; i < g.image_count; i++) {
        memset(&vci, 0, sizeof(vci));
        vci.sType = VK_STRUCTURE_TYPE_IMAGE_VIEW_CREATE_INFO;
        vci.image = g.images[i];
        vci.viewType = VK_IMAGE_VIEW_TYPE_2D;
        vci.format = g.format;
        vci.subresourceRange.aspectMask = VK_IMAGE_ASPECT_COLOR_BIT;
        vci.subresourceRange.levelCount = 1;
        vci.subresourceRange.layerCount = 1;
        res = vkCreateImageView(g.device, &vci, NULL, &g.views[i]);
        if (res != VK_SUCCESS) {
            fprintf(stderr, "vulkan-wsi: vkCreateImageView failed (%d)\n",
                    (int)res);
            return -1;
        }
    }

    if (create_render_pass() != 0 || create_pipeline() != 0)
        return -1;

    for (i = 0; i < g.image_count; i++) {
        memset(&fci, 0, sizeof(fci));
        fci.sType = VK_STRUCTURE_TYPE_FRAMEBUFFER_CREATE_INFO;
        fci.renderPass = g.render_pass;
        fci.attachmentCount = 1;
        fci.pAttachments = &g.views[i];
        fci.width = extent.width;
        fci.height = extent.height;
        fci.layers = 1;
        res = vkCreateFramebuffer(g.device, &fci, NULL, &g.framebuffers[i]);
        if (res != VK_SUCCESS) {
            fprintf(stderr, "vulkan-wsi: vkCreateFramebuffer failed (%d)\n",
                    (int)res);
            return -1;
        }
    }

    for (i = 0; i < g.image_count; i++) {
        VkSemaphoreCreateInfo semi;
        memset(&semi, 0, sizeof(semi));
        semi.sType = VK_STRUCTURE_TYPE_SEMAPHORE_CREATE_INFO;
        if (vkCreateSemaphore(g.device, &semi, NULL, &g.render_finished[i]) !=
            VK_SUCCESS) {
            fprintf(stderr, "vulkan-wsi: semaphore create failed\n");
            return -1;
        }
    }

    PLAYOS_LOG_I("vulkan", "swapchain %ux%u format=%d present=%d images=%u",
                 extent.width, extent.height, (int)g.format, (int)chosen_pm,
                 g.image_count);
    return 0;
}

static int
init_vulkan_sync_cmd(void)
{
    VkCommandPoolCreateInfo pci;
    VkCommandBufferAllocateInfo ai;
    VkSemaphoreCreateInfo si;
    VkFenceCreateInfo fi;
    uint32_t i;
    VkResult res;

    memset(&pci, 0, sizeof(pci));
    pci.sType = VK_STRUCTURE_TYPE_COMMAND_POOL_CREATE_INFO;
    pci.flags = VK_COMMAND_POOL_CREATE_RESET_COMMAND_BUFFER_BIT;
    pci.queueFamilyIndex = g.queue_family;
    res = vkCreateCommandPool(g.device, &pci, NULL, &g.command_pool);
    if (res != VK_SUCCESS) {
        fprintf(stderr, "vulkan-wsi: vkCreateCommandPool failed (%d)\n", (int)res);
        return -1;
    }

    memset(&ai, 0, sizeof(ai));
    ai.sType = VK_STRUCTURE_TYPE_COMMAND_BUFFER_ALLOCATE_INFO;
    ai.commandPool = g.command_pool;
    ai.level = VK_COMMAND_BUFFER_LEVEL_PRIMARY;
    ai.commandBufferCount = MAX_FRAMES_IN_FLIGHT;
    res = vkAllocateCommandBuffers(g.device, &ai, g.command_buffers);
    if (res != VK_SUCCESS) {
        fprintf(stderr, "vulkan-wsi: vkAllocateCommandBuffers failed (%d)\n",
                (int)res);
        return -1;
    }

    memset(&si, 0, sizeof(si));
    si.sType = VK_STRUCTURE_TYPE_SEMAPHORE_CREATE_INFO;
    memset(&fi, 0, sizeof(fi));
    fi.sType = VK_STRUCTURE_TYPE_FENCE_CREATE_INFO;
    fi.flags = VK_FENCE_CREATE_SIGNALED_BIT;

    for (i = 0; i < MAX_FRAMES_IN_FLIGHT; i++) {
        if (vkCreateSemaphore(g.device, &si, NULL, &g.image_available[i]) !=
                VK_SUCCESS ||
            vkCreateFence(g.device, &fi, NULL, &g.in_flight[i]) != VK_SUCCESS) {
            fprintf(stderr, "vulkan-wsi: sync create failed\n");
            return -1;
        }
    }
    return 0;
}

static void
recreate_swapchain(void)
{
    destroy_swapchain();
    if (create_swapchain() != 0)
        g.exit_code = 1;
}

static int
draw_frame(void)
{
    uint32_t frame = g.current_frame;
    uint32_t image_index = 0;
    VkResult res;
    VkCommandBuffer cb;
    VkCommandBufferBeginInfo bi;
    VkRenderPassBeginInfo rpbi;
    VkClearValue clear;
    VkViewport viewport;
    VkRect2D scissor;
    float push[2];
    VkPipelineStageFlags wait_stage = VK_PIPELINE_STAGE_COLOR_ATTACHMENT_OUTPUT_BIT;
    VkSubmitInfo si;
    VkPresentInfoKHR pi;

    vkWaitForFences(g.device, 1, &g.in_flight[frame], VK_TRUE, UINT64_MAX);

    res = vkAcquireNextImageKHR(g.device, g.swapchain, UINT64_MAX,
                                g.image_available[frame], VK_NULL_HANDLE,
                                &image_index);
    if (res == VK_ERROR_OUT_OF_DATE_KHR) {
        recreate_swapchain();
        return g.exit_code == 0 ? 0 : -1;
    }
    if (res != VK_SUCCESS && res != VK_SUBOPTIMAL_KHR) {
        fprintf(stderr, "vulkan-wsi: vkAcquireNextImageKHR failed (%d)\n",
                (int)res);
        return -1;
    }

    vkResetFences(g.device, 1, &g.in_flight[frame]);

    cb = g.command_buffers[frame];
    vkResetCommandBuffer(cb, 0);
    memset(&bi, 0, sizeof(bi));
    bi.sType = VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO;
    res = vkBeginCommandBuffer(cb, &bi);
    if (res != VK_SUCCESS)
        return -1;

    double t = (double)(now_ms() - g.start_ms) / 1000.0;
    push[0] = (float)t;
    push[1] = g.tint;

    memset(&clear, 0, sizeof(clear));
    clear.color.float32[0] = 0.04f;
    clear.color.float32[1] = 0.06f;
    clear.color.float32[2] = 0.12f;
    clear.color.float32[3] = 1.0f;

    memset(&rpbi, 0, sizeof(rpbi));
    rpbi.sType = VK_STRUCTURE_TYPE_RENDER_PASS_BEGIN_INFO;
    rpbi.renderPass = g.render_pass;
    rpbi.framebuffer = g.framebuffers[image_index];
    rpbi.renderArea.extent = g.extent;
    rpbi.clearValueCount = 1;
    rpbi.pClearValues = &clear;
    vkCmdBeginRenderPass(cb, &rpbi, VK_SUBPASS_CONTENTS_INLINE);
    vkCmdBindPipeline(cb, VK_PIPELINE_BIND_POINT_GRAPHICS, g.pipeline);

    memset(&viewport, 0, sizeof(viewport));
    viewport.width = (float)g.extent.width;
    viewport.height = (float)g.extent.height;
    viewport.minDepth = 0.0f;
    viewport.maxDepth = 1.0f;
    memset(&scissor, 0, sizeof(scissor));
    scissor.extent = g.extent;
    vkCmdSetViewport(cb, 0, 1, &viewport);
    vkCmdSetScissor(cb, 0, 1, &scissor);
    vkCmdPushConstants(cb, g.pipeline_layout,
                       VK_SHADER_STAGE_VERTEX_BIT | VK_SHADER_STAGE_FRAGMENT_BIT,
                       0, sizeof(push), push);
    vkCmdDraw(cb, 3, 1, 0, 0);
    vkCmdEndRenderPass(cb);

    if (vkEndCommandBuffer(cb) != VK_SUCCESS)
        return -1;

    memset(&si, 0, sizeof(si));
    si.sType = VK_STRUCTURE_TYPE_SUBMIT_INFO;
    si.waitSemaphoreCount = 1;
    si.pWaitSemaphores = &g.image_available[frame];
    si.pWaitDstStageMask = &wait_stage;
    si.commandBufferCount = 1;
    si.pCommandBuffers = &cb;
    si.signalSemaphoreCount = 1;
    si.pSignalSemaphores = &g.render_finished[image_index];
    res = vkQueueSubmit(g.queue, 1, &si, g.in_flight[frame]);
    if (res != VK_SUCCESS) {
        fprintf(stderr, "vulkan-wsi: vkQueueSubmit failed (%d)\n", (int)res);
        return -1;
    }

    memset(&pi, 0, sizeof(pi));
    pi.sType = VK_STRUCTURE_TYPE_PRESENT_INFO_KHR;
    pi.waitSemaphoreCount = 1;
    pi.pWaitSemaphores = &g.render_finished[image_index];
    pi.swapchainCount = 1;
    pi.pSwapchains = &g.swapchain;
    pi.pImageIndices = &image_index;
    res = vkQueuePresentKHR(g.queue, &pi);
    if (res == VK_ERROR_OUT_OF_DATE_KHR || res == VK_SUBOPTIMAL_KHR) {
        recreate_swapchain();
        return g.exit_code == 0 ? 0 : -1;
    }
    if (res != VK_SUCCESS) {
        fprintf(stderr, "vulkan-wsi: vkQueuePresentKHR failed (%d)\n", (int)res);
        return -1;
    }

    g.current_frame = (frame + 1) % MAX_FRAMES_IN_FLIGHT;
    g.frames++;
    return 0;
}

static int
pump_wayland(int timeout_ms)
{
    struct pollfd fds[2];
    int n = 0;
    int lc_fd;

    if (!g.display)
        return -1;
    wl_display_dispatch_pending(g.display);
    if (wl_display_flush(g.display) < 0)
        return -1;

    fds[0].fd = wl_display_get_fd(g.display);
    fds[0].events = POLLIN;
    fds[0].revents = 0;
    n = 1;
    lc_fd = playos_lifecycle_fd();
    if (lc_fd >= 0) {
        fds[n].fd = lc_fd;
        fds[n].events = POLLIN;
        fds[n].revents = 0;
        n++;
    }
    if (poll(fds, (nfds_t)n, timeout_ms) > 0) {
        if (fds[0].revents & (POLLIN | POLLERR | POLLHUP)) {
            if (wl_display_dispatch(g.display) < 0)
                return -1;
        }
    }
    wl_display_dispatch_pending(g.display);
    return 0;
}

static void
cleanup(void)
{
    if (g.device) {
        vkDeviceWaitIdle(g.device);
    }
    destroy_swapchain();
    if (g.device) {
        uint32_t i;
        for (i = 0; i < MAX_FRAMES_IN_FLIGHT; i++) {
            if (g.image_available[i])
                vkDestroySemaphore(g.device, g.image_available[i], NULL);
            if (g.in_flight[i])
                vkDestroyFence(g.device, g.in_flight[i], NULL);
        }
        if (g.command_pool)
            vkDestroyCommandPool(g.device, g.command_pool, NULL);
        vkDestroyDevice(g.device, NULL);
    }
    if (g.surface_khr)
        vkDestroySurfaceKHR(g.instance, g.surface_khr, NULL);
    if (g.instance)
        vkDestroyInstance(g.instance, NULL);
    if (g.toplevel)
        xdg_toplevel_destroy(g.toplevel);
    if (g.xdg_surface)
        xdg_surface_destroy(g.xdg_surface);
    if (g.surface)
        wl_surface_destroy(g.surface);
    if (g.wm_base)
        xdg_wm_base_destroy(g.wm_base);
    if (g.compositor)
        wl_compositor_destroy(g.compositor);
    if (g.registry)
        wl_registry_destroy(g.registry);
    if (g.display) {
        wl_display_flush(g.display);
        wl_display_disconnect(g.display);
    }
}

int
main(void)
{
    g.running = 1;
    signal(SIGTERM, handle_signal);
    signal(SIGINT, handle_signal);
    if (init_wayland() != 0 || init_vulkan_instance() != 0 ||
        pick_physical_device() != 0 || create_logical_device() != 0 ||
        init_vulkan_sync_cmd() != 0 || create_swapchain() != 0) {
        cleanup();
        return 1;
    }

    PLAYOS_LOG_I("vulkan-wsi", "size=%dx%d", g.width, g.height);
    g.start_ms = now_ms();

    while (g.running && !g_signal_stop) {
        unsigned long long frame_start;

        handle_lifecycle();
        if (!g.running || g_signal_stop)
            break;
        if (pump_wayland(g.backgrounded ? 50 : 0) != 0) {
            if (g_signal_stop)
                break;
            g.exit_code = 1;
            break;
        }
        if (g_signal_stop)
            break;

        if (g.pending_width > 0 && g.pending_height > 0 &&
            (g.pending_width != g.width || g.pending_height != g.height)) {
            g.width = g.pending_width;
            g.height = g.pending_height;
            recreate_swapchain();
            if (g.exit_code != 0)
                break;
        }
        handle_input();
        if (!g.running || g.backgrounded)
            continue;

        frame_start = now_ms();
        if (draw_frame() != 0) {
            g.exit_code = 1;
            break;
        }
        {
            unsigned long long elapsed = now_ms() - frame_start;
            if (elapsed < 16)
                sleep_ms(16 - elapsed);
        }
    }

    PLAYOS_LOG_I("vulkan-wsi", "exiting frames=%llu", g.frames);
    cleanup();
    return g.exit_code;
}
