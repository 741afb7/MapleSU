#include "kernel_payload_io_fixture.h"
#include <fstream>
#include <iterator>
#include <cstdio>

int main(int argc, char** argv) {
    assert(argc == 2);
    std::ifstream input(argv[1], std::ios::binary); assert(input);
    const std::vector<uint8_t> btf{std::istreambuf_iterator<char>(input), {}};
    for (const auto& bundle : kernel_policy_bundles()) {
        if (bundle.kernel_series != "6.1") continue;
        assert(bundle.compatibility);
        std::map<std::string, std::string> values(bundle.compatibility->config.begin(), bundle.compatibility->config.end());
        values["CONFIG_ARCH_WANTS_DYNAMIC_TASK_STRUCT"] = "y";
        values["CONFIG_TRIM_UNUSED_KSYMS"] = "y";
        std::string config;
        for (const auto& [key, value] : values) config += key + "=" + value + "\n";
        Io io;
        for (const auto& entry : bundle.compatibility->native_code)
            io.native_bytes[io.lookup(entry.name.c_str())] = entry.entries.front();
        for (unsigned i = 0; i < std::size(hook_names); ++i)
            io.native_bytes[io.lookup(hook_names[i])] = bundle.hook_code[i];
        io.events.clear();
        try {
            preflight_policy_view(bundle, "0252b5973d0b61a7c56b64ccc4f9e264e24d3df7", bundle.page_size, btf,
                                  io, "6.1.157-android14-11-issue50", config);
        } catch (const std::runtime_error& error) {
            std::fprintf(stderr, "Issue50 preflight failed: %s\n", error.what());
            return 1;
        }
        assert(!io.allocations && !io.hooks && !io.activation_enabled);
        assert(!io.selected_image.empty());
        std::puts("Issue50 y/y config preflight passed before allocation");
        return 0;
    }
    std::fputs("Issue50 bundle missing\n", stderr);
    return 1;
}
