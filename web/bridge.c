#include "malmoi_bridge.h"
#include "malmoi_refine.h"

#include <stdlib.h>
#include <string.h>

int malmoi_web_search(const Malmoi *engine, const char *text, MalmoiSenseResult *out,
                      size_t capacity, size_t *count) {
    return malmoi_search_senses(engine, text, out, capacity, count);
}

int malmoi_web_similar(const Malmoi *engine, const char *word, MalmoiResult *out,
                       size_t capacity, size_t *count) {
    return malmoi_similar(engine, word, out, capacity, count);
}

int malmoi_web_bridge(const Malmoi *engine, const char *from, const char *to,
                      MalmoiStep *out, size_t capacity, size_t *count) {
    return malmoi_bridge(engine, from, to, NULL, out, capacity, count);
}

int malmoi_web_bridge_observe(const Malmoi *engine, const char *from, const char *to,
                             MalmoiStep *out, size_t capacity, size_t *count,
                             MalmoiBridgeObserver observe) {
    return malmoi_bridge_observe(engine, from, to, NULL, out, capacity, count, observe);
}

int malmoi_web_analyze(const Malmoi *engine, const char *text, MalmoiRepeat *out,
                       size_t capacity, size_t *count) {
    MalmoiRefineOptions options;
    malmoi_refine_default_options(&options);
    options.suggestions = 0;  /* Suggestions are requested after choosing a sense. */
    return malmoi_refine_find(engine, text, &options, out, capacity, count);
}

int malmoi_web_meanings(const Malmoi *engine, const char *word, MalmoiMeaning *out,
                        size_t capacity, size_t *count) {
    return malmoi_refine_meanings(engine, word, out, capacity, count);
}

static int find_repeat(const Malmoi *engine, const char *text, const char *word,
                       MalmoiRepeat *repeat) {
    size_t length = strlen(text), count = 0, i;
    /* Each qualifying repeat needs at least two two-syllable Hangul words. */
    size_t capacity = length / 12 + 1;
    MalmoiRepeat *repeats;
    int rc;

    if (length > MALMOI_REFINE_TEXT_MAX) return MALMOI_LIMIT;
    repeats = calloc(capacity, sizeof(*repeats));
    if (!repeats) return MALMOI_MEMORY;
    rc = malmoi_web_analyze(engine, text, repeats, capacity, &count);
    if (rc == MALMOI_OK) {
        rc = MALMOI_NOT_FOUND;
        for (i = 0; i < count; ++i) {
            if (strcmp(repeats[i].word, word) != 0) continue;
            *repeat = repeats[i];
            rc = MALMOI_OK;
            break;
        }
    }
    free(repeats);
    return rc;
}

int malmoi_web_suggest(const Malmoi *engine, const char *text, const char *word,
                       int64_t sense_id, MalmoiRepeat *out) {
    MalmoiRefineOptions options;
    int rc = find_repeat(engine, text, word, out);
    if (rc != MALMOI_OK) return rc;
    malmoi_refine_default_options(&options);
    return malmoi_refine_suggest(engine, out, sense_id, options.suggestions);
}

int malmoi_web_apply(const Malmoi *engine, const char *text, const char *word,
                     const char *replacement, const size_t *selected, size_t count,
                     char *out, size_t capacity) {
    MalmoiRepeat repeat;
    unsigned char which[MALMOI_REFINE_MAX_SPANS] = {0};
    size_t i;
    int rc = find_repeat(engine, text, word, &repeat);
    if (rc != MALMOI_OK) return rc;
    for (i = 0; i < count; ++i) {
        if (selected[i] >= repeat.span_count || which[selected[i]]) return MALMOI_ARGUMENT;
        which[selected[i]] = 1;
    }
    return malmoi_refine_apply(text, &repeat, which, replacement, out, capacity);
}
