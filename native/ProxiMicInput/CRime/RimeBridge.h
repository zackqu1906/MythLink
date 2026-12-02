#include <rime_api.h>

static inline RimeApi *MythlinkRimeAPI(void) {
    RimeApi *api = rime_get_api();
    return api && api->data_size >= (int)(sizeof(*api) - sizeof(api->data_size)) ? api : NULL;
}

static inline RimeTraits MythlinkRimeTraits(void) {
    RIME_STRUCT(RimeTraits, traits);
    return traits;
}

static inline RimeCommit MythlinkRimeCommit(void) {
    RIME_STRUCT(RimeCommit, commit);
    return commit;
}

static inline RimeContext MythlinkRimeContext(void) {
    RIME_STRUCT(RimeContext, context);
    return context;
}
