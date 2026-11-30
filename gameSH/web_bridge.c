#define _POSIX_C_SOURCE 200809L
#include "wordgame.h"
#include <stdio.h>
#include <stdlib.h>

/* Called serially by the Python HTTP server. The dictionary is shared. */
void *maldalmi_create(const Malmoi *engine, const char *base) {
    if (!engine || !base) return NULL;
    Game *g = calloc(1, sizeof(*g));
    if (!g) return NULL;
    if (game_init(g, engine, base) != MALMOI_OK) { free(g); return NULL; }
    return g;
}
void maldalmi_destroy(void *handle) {
    if (handle) { game_free(handle); free(handle); }
}
int maldalmi_submit(void *handle, const char *word) {
    Record *record;
    return handle && word ? game_submit(handle, word, &record) : SUBMIT_ERROR;
}
void maldalmi_timeout(void *handle) { if (handle) game_timeout(handle); }

static void quoted(FILE *out, const char *s) {
    fputc('"', out);
    for (const unsigned char *p = (const unsigned char *)s; *p; ++p) {
        if (*p == '"' || *p == '\\') fputc('\\', out);
        if (*p < 32) fprintf(out, "\\u%04x", *p); else fputc(*p, out);
    }
    fputc('"', out);
}
const char *maldalmi_state(void *handle) {
    static char buffer[65536];
    Game *g = handle;
    if (!g) return "{}";
    FILE *out = fmemopen(buffer, sizeof(buffer), "w");
    if (!out) return "{}";
    fputs("{\"base\":", out); quoted(out, g->base);
    fprintf(out, ",\"threshold\":%.8f,\"life\":[%d,%d],\"success\":[%d,%d],\"turn\":%d,\"finished\":%s,\"winner\":%d,\"endReason\":%d,\"turnSeconds\":%d,\"rankLimit\":%d,\"maxRecords\":%d,\"history\":[",
        g->threshold, g->life[0], g->life[1], g->success[0], g->success[1],
        g->turn, g->finished ? "true" : "false", g->winner, g->endReason,
        TURN_SECONDS, RANK_LIMIT, MAX_RECORDS);
    for (int i = 0; i < g->recordCount; ++i) {
        Record *r = &g->records[i];
        if (i) fputc(',', out);
        fprintf(out, "{\"player\":%d,\"word\":", r->player); quoted(out, r->word);
        fprintf(out, ",\"score\":%.8f,\"rank\":%d,\"passed\":%s}", r->score, r->rank, r->passed ? "true" : "false");
    }
    fputs("]}", out); fclose(out);
    return buffer;
}
