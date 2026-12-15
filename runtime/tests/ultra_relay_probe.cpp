#define main maplesu_client_main
#include "../src/su_main.cpp"
#undef main

#include <cstdint>

static uint64_t moved_bytes;
extern "C" void* __real_memmove(void*, const void*, size_t);
extern "C" ssize_t __real_write(int, const void*, size_t);
extern "C" void* __wrap_memmove(void* output, const void* input, size_t size) {
    moved_bytes += size;
    return __real_memmove(output, input, size);
}
extern "C" ssize_t __wrap_write(int descriptor, const void* input, size_t size) {
    // A real short write exercises the production relay's queued suffix.
    return __real_write(descriptor, input, descriptor == STDOUT_FILENO ? std::min<size_t>(size, 1024) : size);
}

int main(int argc, char** argv) {
    if (argc != 3) return 64;
    maplesu::SuRequest request;
    request.terminals = 2;
    const int result = relay(std::atoi(argv[1]), std::atoi(argv[2]), request);
    std::fprintf(stderr, "relay-moved-bytes=%llu\n", static_cast<unsigned long long>(moved_bytes));
    return result;
}
