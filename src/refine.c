#include "malmoi_refine.h"
#include "internal/sense_filter.h"

#include <stdlib.h>
#include <string.h>

/* ---------- 한글 글자 다루기 ---------- */

/* text[i]에서 시작하는 UTF-8 글자 하나가 한글 음절(가~힣)이면 그 코드를 돌려줘요.
 * 한글 음절은 UTF-8로 항상 3바이트예요. 아니면 0. */
static unsigned hangul_at(const unsigned char *s, size_t n, size_t i) {
    unsigned cp;
    if (i + 3 > n || (s[i] & 0xF0) != 0xE0 || (s[i + 1] & 0xC0) != 0x80 ||
        (s[i + 2] & 0xC0) != 0x80)
        return 0;
    cp = ((unsigned)(s[i] & 0x0F) << 12) | ((unsigned)(s[i + 1] & 0x3F) << 6) |
         (unsigned)(s[i + 2] & 0x3F);
    return (cp >= 0xAC00 && cp <= 0xD7A3) ? cp : 0;
}

/* 마지막 글자의 받침: 0 = 없음, 8 = ㄹ, 그 밖의 수 = 다른 받침, -1 = 한글이 아님 */
static int final_consonant(const char *word) {
    size_t n = strlen(word);
    unsigned cp;
    if (n < 3) return -1;
    cp = hangul_at((const unsigned char *)word, n, n - 3);
    if (!cp) return -1;
    return (int)((cp - 0xAC00) % 28);
}

/* ---------- 조사 ---------- */

/* 떼어 볼 조사. 긴 것부터 확인해야 '에서'를 '서'보다 먼저 찾아요. */
static const char *const PARTICLES[] = {
    "들에게서", "들에게", "들에서", "들이", "들은", "들을", "들의", "들도", "들과", "들로",
    "으로부터", "에게서", "으로써", "으로서", "이라도", "이라고", "이라는",
    "에서는", "에서도", "에게는", "에게도", "로부터",
    "까지", "부터", "에서", "에게", "한테", "으로", "보다", "처럼", "만큼",
    "마저", "조차", "이나", "이랑", "하고", "께서", "라도", "라고", "라는",
    "와는", "과는", "로써", "로서", "은", "는", "이", "가", "을", "를", "에",
    "의", "도", "만", "로", "와", "과", "랑", "나", "들",
    NULL
};

/* 받침에 따라 바뀌는 조사 짝: {받침 있을 때, 받침 없을 때} */
static const char *const PAIRS[][2] = {
    {"은", "는"}, {"이", "가"}, {"을", "를"}, {"과", "와"}, {"과는", "와는"},
    {"이나", "나"}, {"이랑", "랑"}, {"이라도", "라도"}, {"이라고", "라고"},
    {"이라는", "라는"},
    {NULL, NULL}
};
/* '으로'류는 ㄹ 받침 뒤에서도 받침 없는 쪽을 써요 (물로, 길로). */
static const char *const RO_PAIRS[][2] = {
    {"으로", "로"}, {"으로써", "로써"}, {"으로서", "로서"}, {"으로부터", "로부터"},
    {NULL, NULL}
};

const char *malmoi_refine_fix_particle(const char *word, const char *particle) {
    int jong;
    size_t i;
    if (!word || !particle) return particle;
    jong = final_consonant(word);
    if (jong < 0) return particle;
    for (i = 0; PAIRS[i][0]; ++i) {
        if (!strcmp(particle, PAIRS[i][0]) || !strcmp(particle, PAIRS[i][1]))
            return PAIRS[i][jong ? 0 : 1];
    }
    for (i = 0; RO_PAIRS[i][0]; ++i) {
        if (!strcmp(particle, RO_PAIRS[i][0]) || !strcmp(particle, RO_PAIRS[i][1]))
            return RO_PAIRS[i][(jong == 0 || jong == 8) ? 1 : 0];
    }
    return particle;
}

/* ---------- 반복 단어 찾기 ---------- */

void malmoi_refine_default_options(MalmoiRefineOptions *options) {
    if (!options) return;
    options->min_count = 2;
    options->min_syllables = 2;
    options->suggestions = 5;
}

typedef struct {
    MalmoiWordExists exists;
    void *userdata;
    size_t min_syllables;
} Checker;

/* token 끝에서 길이가 p바이트인 조사를 뗀 부분이 사전에 있으면 그 길이, 없으면 0 */
static size_t try_strip(const Checker *c, const char *token, size_t n,
                        const char *particle, char *stem) {
    size_t p = strlen(particle), m;
    if (p >= n || memcmp(token + n - p, particle, p)) return 0;
    m = n - p;
    if (m / 3 < c->min_syllables || m >= MALMOI_REFINE_WORD_MAX) return 0;
    memcpy(stem, token, m);
    stem[m] = '\0';
    return c->exists(c->userdata, stem) ? m : 0;
}

/* 어절 token(길이 n)에서 사전에 있는 단어 부분을 찾아요. 순서가 중요해요.
 * 1) 두 글자 이상 조사(에게, 에서, 으로 ...)를 먼저 떼 봐요.
 *    사전에는 '친구에게' 같은 작품 제목도 있어서, 어절 전체를 먼저 보면
 *    '친구'가 아니라 '친구에게'로 세어 버려요.
 * 2) 어절 전체가 단어인지 봐요. '고양이'를 '고양'+'이'로 자르지 않으려면
 *    한 글자 조사보다 먼저 봐야 해요.
 * 3) 한 글자 조사(이, 가, 을 ...)를 떼 봐요.
 * 찾으면 단어 바이트 길이를 돌려주고, 못 찾으면 0. */
static size_t find_stem(const Checker *c, const char *token, size_t n, char *stem) {
    size_t i, m;
    for (i = 0; PARTICLES[i]; ++i) {
        if (strlen(PARTICLES[i]) < 6) continue;
        if ((m = try_strip(c, token, n, PARTICLES[i], stem)) != 0) return m;
    }
    if (n / 3 >= c->min_syllables && n < MALMOI_REFINE_WORD_MAX) {
        memcpy(stem, token, n);
        stem[n] = '\0';
        if (c->exists(c->userdata, stem)) return n;
    }
    for (i = 0; PARTICLES[i]; ++i) {
        if (strlen(PARTICLES[i]) >= 6) continue;
        if ((m = try_strip(c, token, n, PARTICLES[i], stem)) != 0) return m;
    }
    return 0;
}

static int by_count(const void *a, const void *b) {
    const MalmoiRepeat *x = (const MalmoiRepeat *)a, *y = (const MalmoiRepeat *)b;
    if (x->count != y->count) return x->count > y->count ? -1 : 1;
    if (x->spans[0].start != y->spans[0].start)
        return x->spans[0].start < y->spans[0].start ? -1 : 1;
    return 0;
}

int malmoi_refine_scan(const char *text, MalmoiWordExists exists, void *userdata,
                       const MalmoiRefineOptions *options,
                       MalmoiRepeat *out, size_t capacity, size_t *count) {
    const unsigned char *s = (const unsigned char *)text;
    MalmoiRefineOptions defaults;
    MalmoiRepeat *all;
    Checker checker;
    size_t n, i = 0, used = 0, k, written = 0;

    if (!count) return MALMOI_ARGUMENT;
    *count = 0;
    if (!text || !exists || (capacity && !out)) return MALMOI_ARGUMENT;
    n = strlen(text);
    if (n > MALMOI_REFINE_TEXT_MAX) return MALMOI_LIMIT;
    if (!options) {
        malmoi_refine_default_options(&defaults);
        options = &defaults;
    }
    checker.exists = exists;
    checker.userdata = userdata;
    checker.min_syllables = options->min_syllables ? options->min_syllables : 1;

    /* 어절 수는 n/3을 넘지 않아요 (한글 한 글자 = 3바이트) */
    all = (MalmoiRepeat *)calloc(n / 3 + 1, sizeof(*all));
    if (!all) return MALMOI_MEMORY;

    while (i < n) {
        size_t start, length;
        char stem[MALMOI_REFINE_WORD_MAX];
        if (!hangul_at(s, n, i)) { ++i; continue; }
        start = i;
        while (i < n && hangul_at(s, n, i)) i += 3;   /* 한글이 이어지는 한 어절 */
        length = find_stem(&checker, text + start, i - start, stem);
        if (!length) continue;
        for (k = 0; k < used; ++k)
            if (!strcmp(all[k].word, stem)) break;
        if (k == used) {
            memcpy(all[k].word, stem, length + 1);
            ++used;
        }
        if (all[k].span_count < MALMOI_REFINE_MAX_SPANS) {
            MalmoiSpan *span = &all[k].spans[all[k].span_count++];
            span->start = start;
            span->length = length;
            span->tail = (i - start) - length;
        }
        all[k].count++;
    }

    qsort(all, used, sizeof(*all), by_count);
    for (k = 0; k < used && written < capacity; ++k) {
        if (all[k].count < options->min_count) break;
        out[written++] = all[k];
    }
    free(all);
    *count = written;
    return MALMOI_OK;
}

/* ---------- 엔진과 연결 ---------- */

static int engine_has_word(void *userdata, const char *word) {
    const Malmoi *engine = (const Malmoi *)userdata;
    size_t senses = 0;
    float score;
    int rc = malmoi_sense_count(engine, word, &senses);
    if (rc == MALMOI_OK) return senses > 0;
    if (rc != MALMOI_UNSUPPORTED) return 0;
    /* 예전 벡터 엔진은 뜻 목록이 없으니 자기 자신과의 유사도로 확인해요 */
    return malmoi_similarity(engine, word, word, &score) == MALMOI_OK;
}

/* 추천 단어로 쓸 수 있게 다듬어요: 사전 표기의 '-', '^'를 빼고,
 * 한글로만 되어 있어야 해요. 이런 것은 빼요.
 * - 원래 단어와 같거나 원래 단어로 시작하는 말 (친구 -> 친구하다, 학교 -> 학교면)
 * - 원래 단어가 '-다'로 끝나지 않는데 '-다'로 끝나는 말 (명사 자리에 동사가 오지 않게) */
static int clean_suggestion(const char *word, const char *source, char *out) {
    size_t i, j = 0, n = strlen(word), s = strlen(source);
    static const char DA[] = "다";
    for (i = 0; i < n; ++i) {
        if (word[i] == '-' || word[i] == '^') continue;
        if (j + 1 >= MALMOI_REFINE_WORD_MAX) return 0;
        out[j++] = word[i];
    }
    out[j] = '\0';
    if (!j || j % 3) return 0;
    if (j >= s && !memcmp(out, source, s)) return 0;
    if (j >= 3 && !memcmp(out + j - 3, DA, 3) && !(s >= 3 && !memcmp(source + s - 3, DA, 3)))
        return 0;
    for (i = 0; i < j; i += 3)
        if (!hangul_at((const unsigned char *)out, j, i)) return 0;
    return 1;
}

/* ---------- 뜻 고르기와 추천 ---------- */

/* sense_filter.h(유사도 1.000 수정 때 만든 규칙)에 더해, 글을 쓸 때 뜻하지
 * 않았을 고유명사와 은어 뜻을 거르는 문구 */
static const char *const EXTRA_PATTERNS[] = {
    "의 은어", "그린 그림", "작사", "에 있는 면.", "에 있는 이.", "에 있는 리.",
    "에 있는 동.", "에 있는 읍.",
    NULL
};

int malmoi_refine_is_meaning(const char *word, const char *definition) {
    size_t i, n;
    if (!word || !definition) return 0;
    n = strlen(definition);
    if (malmoi_sense_is_reference((const unsigned char *)word, strlen(word),
                                  (const unsigned char *)definition, n))
        return 0;
    for (i = 0; EXTRA_PATTERNS[i]; ++i)
        if (malmoi_bytes_contain((const unsigned char *)definition, n, EXTRA_PATTERNS[i]))
            return 0;
    return 1;
}

/* 뜻풀이를 화면용으로 복사해요. 길면 UTF-8 글자 중간에서 자르지 않게
 * 글자 경계까지 물러난 뒤 "..."를 붙여요. */
static void copy_definition(char *out, const char *definition) {
    size_t n = strlen(definition), limit = MALMOI_REFINE_DEFINITION_MAX - 4;
    if (n <= MALMOI_REFINE_DEFINITION_MAX - 1) {
        memcpy(out, definition, n + 1);
        return;
    }
    while (limit > 0 && ((unsigned char)definition[limit] & 0xC0) == 0x80) --limit;
    memcpy(out, definition, limit);
    memcpy(out + limit, "...", 4);
}

int malmoi_refine_meanings(const Malmoi *engine, const char *word,
                           MalmoiMeaning *out, size_t capacity, size_t *count) {
    size_t senses = 0, i;
    int rc;
    if (!count) return MALMOI_ARGUMENT;
    *count = 0;
    if (!engine || !word || (capacity && !out)) return MALMOI_ARGUMENT;
    rc = malmoi_sense_count(engine, word, &senses);
    if (rc) return rc;
    for (i = 0; i < senses && *count < capacity; ++i) {
        MalmoiSense sense;
        if (malmoi_sense_at(engine, word, i, &sense) != MALMOI_OK || !sense.definition) continue;
        if (!malmoi_refine_is_meaning(word, sense.definition)) continue;
        out[*count].sense_id = sense.sense_id;
        copy_definition(out[*count].definition, sense.definition);
        ++*count;
    }
    return MALMOI_OK;
}

int malmoi_refine_suggest(const Malmoi *engine, MalmoiRepeat *repeat,
                          int64_t sense_id, size_t k) {
    MalmoiResult results[32];
    size_t found = 0, i;
    int rc;
    if (!engine || !repeat) return MALMOI_ARGUMENT;
    repeat->suggestion_count = 0;
    if (k > MALMOI_REFINE_MAX_SUGGESTIONS) k = MALMOI_REFINE_MAX_SUGGESTIONS;
    if (!k) return MALMOI_OK;
    /* 걸러질 것을 생각해서 넉넉히 받아요 */
    if (sense_id >= 0)
        rc = malmoi_similar_sense(engine, repeat->word, sense_id, results, 32, &found);
    else
        rc = malmoi_similar(engine, repeat->word, results, 32, &found);
    if (rc) return rc;
    for (i = 0; i < found && repeat->suggestion_count < k; ++i) {
        char *slot = repeat->suggestions[repeat->suggestion_count];
        size_t j;
        int duplicate = 0;
        if (!results[i].word || !clean_suggestion(results[i].word, repeat->word, slot)) continue;
        for (j = 0; j < repeat->suggestion_count; ++j)
            if (!strcmp(repeat->suggestions[j], slot)) duplicate = 1;
        if (duplicate) continue;
        repeat->scores[repeat->suggestion_count++] = results[i].score;
    }
    return MALMOI_OK;
}

int malmoi_refine_find(const Malmoi *engine, const char *text,
                       const MalmoiRefineOptions *options,
                       MalmoiRepeat *out, size_t capacity, size_t *count) {
    MalmoiRefineOptions defaults;
    size_t r;
    int rc;

    if (!count) return MALMOI_ARGUMENT;
    *count = 0;
    if (!engine) return MALMOI_ARGUMENT;
    if (!options) {
        malmoi_refine_default_options(&defaults);
        options = &defaults;
    }
    rc = malmoi_refine_scan(text, engine_has_word, (void *)engine, options, out, capacity, count);
    if (rc) return rc;
    /* 처음 목록에는 단어 전체 기준 추천을 채워요. 추천이 없어도 오류는 아니에요. */
    for (r = 0; r < *count; ++r)
        (void)malmoi_refine_suggest(engine, &out[r], -1, options->suggestions);
    return MALMOI_OK;
}

/* ---------- 바꾸기 ---------- */

int malmoi_refine_apply(const char *text, const MalmoiRepeat *repeat,
                        const unsigned char *which, const char *replacement,
                        char *out, size_t capacity) {
    size_t n, pos = 0, used = 0, i, r;
    if (!text || !repeat || !which || !replacement || !out || !capacity)
        return MALMOI_ARGUMENT;
    n = strlen(text);
    r = strlen(replacement);
    if (!r || r >= MALMOI_REFINE_WORD_MAX) return MALMOI_ARGUMENT;
    for (i = 0; i < repeat->span_count; ++i) {
        const MalmoiSpan *span = &repeat->spans[i];
        const char *piece;
        size_t piece_length, copy;
        char particle[MALMOI_REFINE_WORD_MAX];
        if (!which[i]) continue;
        if (span->start < pos || span->start + span->length + span->tail > n ||
            span->tail >= MALMOI_REFINE_WORD_MAX)
            return MALMOI_ARGUMENT;
        /* 바꿀 단어 앞까지 그대로 복사 */
        copy = span->start - pos;
        if (used + copy >= capacity) return MALMOI_LIMIT;
        memcpy(out + used, text + pos, copy);
        used += copy;
        /* 새 단어 */
        if (used + r >= capacity) return MALMOI_LIMIT;
        memcpy(out + used, replacement, r);
        used += r;
        /* 받침에 맞춘 조사 */
        memcpy(particle, text + span->start + span->length, span->tail);
        particle[span->tail] = '\0';
        piece = span->tail ? malmoi_refine_fix_particle(replacement, particle) : "";
        piece_length = strlen(piece);
        if (used + piece_length >= capacity) return MALMOI_LIMIT;
        memcpy(out + used, piece, piece_length);
        used += piece_length;
        pos = span->start + span->length + span->tail;
    }
    if (used + (n - pos) >= capacity) return MALMOI_LIMIT;
    memcpy(out + used, text + pos, n - pos);
    used += n - pos;
    out[used] = '\0';
    return MALMOI_OK;
}
