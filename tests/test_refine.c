/* 반복 표현 다듬기 테스트. 작은 가짜 사전을 써서 엔진 없이 돌아가요. */
#include "malmoi_refine.h"

#include <stdio.h>
#include <string.h>

static int failures = 0;
#define CHECK(x)                                                     \
    do {                                                             \
        if (!(x)) {                                                  \
            fprintf(stderr, "FAIL line %d: %s\n", __LINE__, #x);     \
            failures++;                                              \
        }                                                            \
    } while (0)

/* 가짜 사전 */
static const char *const WORDS[] = {
    "사람", "고양이", "고양", "학교", "친구", "친구에게", "사과", "아이", "물", "그리고", "정말", NULL
};
static int fake_exists(void *userdata, const char *word) {
    size_t i;
    (void)userdata;
    for (i = 0; WORDS[i]; ++i)
        if (!strcmp(WORDS[i], word)) return 1;
    return 0;
}

static const MalmoiRepeat *find_word(const MalmoiRepeat *list, size_t n, const char *word) {
    size_t i;
    for (i = 0; i < n; ++i)
        if (!strcmp(list[i].word, word)) return &list[i];
    return NULL;
}

/* 1. 조사를 떼고 같은 단어로 셈 */
static void test_counts_with_particles(void) {
    MalmoiRepeat out[8];
    size_t n = 0;
    const MalmoiRepeat *r;
    const char *text = "사람이 왔다. 그 사람은 친구를 불렀고, 친구가 사람을 반겼다.";
    CHECK(malmoi_refine_scan(text, fake_exists, NULL, NULL, out, 8, &n) == MALMOI_OK);
    CHECK(n == 2);
    CHECK(!strcmp(out[0].word, "사람"));          /* 3번: 가장 많이 나온 단어가 먼저 */
    CHECK(out[0].count == 3);
    r = find_word(out, n, "친구");
    CHECK(r && r->count == 2);
}

/* 2. 위치와 조사 길이 */
static void test_spans(void) {
    MalmoiRepeat out[4];
    size_t n = 0;
    const char *text = "학교에서 학교로";
    CHECK(malmoi_refine_scan(text, fake_exists, NULL, NULL, out, 4, &n) == MALMOI_OK);
    CHECK(n == 1 && out[0].span_count == 2);
    CHECK(out[0].spans[0].start == 0 && out[0].spans[0].length == 6 && out[0].spans[0].tail == 6);
    CHECK(out[0].spans[1].start == 13 && out[0].spans[1].tail == 3);
}

/* 3. 어절 전체가 사전 단어면 조사로 자르지 않음 (고양이 != 고양+이) */
static void test_whole_word_first(void) {
    MalmoiRepeat out[4];
    size_t n = 0;
    CHECK(malmoi_refine_scan("고양이 고양이가", fake_exists, NULL, NULL, out, 4, &n) == MALMOI_OK);
    CHECK(n == 1 && !strcmp(out[0].word, "고양이") && out[0].count == 2);
    CHECK(out[0].spans[0].tail == 0 && out[0].spans[1].tail == 3);
}

/* 3-1. 두 글자 조사는 먼저 뗌: 사전에 '친구에게'(작품 제목)가 있어도 '친구'로 셈 */
static void test_long_particle_first(void) {
    MalmoiRepeat out[4];
    size_t n = 0;
    CHECK(malmoi_refine_scan("친구에게 친구가", fake_exists, NULL, NULL, out, 4, &n) == MALMOI_OK);
    CHECK(n == 1 && !strcmp(out[0].word, "친구") && out[0].count == 2);
    CHECK(out[0].spans[0].tail == 6);
}

/* 4. 한 글자 단어(물)는 기본값으로 빼고, 옵션으로 넣을 수 있음 */
static void test_min_syllables(void) {
    MalmoiRepeat out[4];
    MalmoiRefineOptions options;
    size_t n = 9;
    CHECK(malmoi_refine_scan("물을 마시고 물을 또 마셨다", fake_exists, NULL, NULL, out, 4, &n) == MALMOI_OK);
    CHECK(n == 0);
    malmoi_refine_default_options(&options);
    options.min_syllables = 1;
    CHECK(malmoi_refine_scan("물을 마시고 물을 또 마셨다", fake_exists, NULL, &options, out, 4, &n) == MALMOI_OK);
    CHECK(n == 1 && !strcmp(out[0].word, "물"));
}

/* 5. 한 번만 나온 단어, 사전에 없는 단어, 한글이 아닌 글자는 무시 */
static void test_ignores(void) {
    MalmoiRepeat out[4];
    size_t n = 9;
    CHECK(malmoi_refine_scan("사람 ABC 123 먹었다 먹었다 사과", fake_exists, NULL, NULL, out, 4, &n) == MALMOI_OK);
    CHECK(n == 0);
}

/* 6. 받침에 맞는 조사 */
static void test_fix_particle(void) {
    CHECK(!strcmp(malmoi_refine_fix_particle("사과", "을"), "를"));
    CHECK(!strcmp(malmoi_refine_fix_particle("사람", "를"), "을"));
    CHECK(!strcmp(malmoi_refine_fix_particle("친구", "이"), "가"));
    CHECK(!strcmp(malmoi_refine_fix_particle("학생", "는"), "은"));
    CHECK(!strcmp(malmoi_refine_fix_particle("친구", "과"), "와"));
    CHECK(!strcmp(malmoi_refine_fix_particle("물", "으로"), "로"));     /* ㄹ 받침 */
    CHECK(!strcmp(malmoi_refine_fix_particle("학교", "으로"), "로"));
    CHECK(!strcmp(malmoi_refine_fix_particle("집", "로"), "으로"));
    CHECK(!strcmp(malmoi_refine_fix_particle("친구", "에게"), "에게")); /* 안 바뀌는 조사 */
    CHECK(!strcmp(malmoi_refine_fix_particle("ABC", "을"), "을"));      /* 한글이 아니면 그대로 */
}

/* 7. 고른 위치만 바꾸고 조사도 고침 */
static void test_apply(void) {
    MalmoiRepeat out[4];
    unsigned char which[MALMOI_REFINE_MAX_SPANS] = {0};
    char result[256];
    size_t n = 0;
    const char *text = "사람이 왔다. 그 사람을 보고 사람과 웃었다.";
    CHECK(malmoi_refine_scan(text, fake_exists, NULL, NULL, out, 4, &n) == MALMOI_OK);
    CHECK(n == 1 && out[0].span_count == 3);
    which[1] = which[2] = 1;                                  /* 첫 번째는 그대로 */
    CHECK(malmoi_refine_apply(text, &out[0], which, "친구", result, sizeof(result)) == MALMOI_OK);
    CHECK(!strcmp(result, "사람이 왔다. 그 친구를 보고 친구와 웃었다."));
    which[0] = 1;
    CHECK(malmoi_refine_apply(text, &out[0], which, "인간", result, sizeof(result)) == MALMOI_OK);
    CHECK(!strcmp(result, "인간이 왔다. 그 인간을 보고 인간과 웃었다."));
}

/* 7-1. 고를 만한 뜻 거르기 (유사도 1.000 수정 때 만든 sense_filter.h 규칙 + 고유명사·은어) */
static void test_is_meaning(void) {
    CHECK(malmoi_refine_is_meaning("사과", "사과나무의 열매."));
    CHECK(malmoi_refine_is_meaning("친구", "가깝게 오래 사귄 사람."));
    CHECK(!malmoi_refine_is_meaning("감", "‘베’의 방언"));                         /* 방언 */
    CHECK(!malmoi_refine_is_meaning("친구", "윤정수 감독이 만든 영화."));          /* 영화 제목 */
    CHECK(!malmoi_refine_is_meaning("친구", "김민기 작사·작곡의 대중가요."));      /* 노래 제목 */
    CHECK(!malmoi_refine_is_meaning("사과", "이인성이 그린 그림."));               /* 그림 제목 */
    CHECK(!malmoi_refine_is_meaning("학교", "죄수들의 은어로, ‘교도소’를 이르는 말.")); /* 은어 */
    CHECK(!malmoi_refine_is_meaning("학교", "전라남도 함평군의 남부에 있는 면. 남쪽은 영산강과 맞닿아 있다."));
    CHECK(!malmoi_refine_is_meaning("학교", "전라남도 나주시 문평면에 있는 이. 대부분 구릉성 산지이다."));
    CHECK(!malmoi_refine_is_meaning(NULL, "뜻"));
}

/* 8. 결과 칸이 모자라면 LIMIT, 잘못된 인자는 ARGUMENT */
static void test_errors(void) {
    MalmoiRepeat out[2];
    unsigned char which[MALMOI_REFINE_MAX_SPANS] = {1, 1};
    char small[8];
    size_t n = 0;
    const char *text = "친구가 친구를";
    CHECK(malmoi_refine_scan(text, fake_exists, NULL, NULL, out, 2, &n) == MALMOI_OK && n == 1);
    CHECK(malmoi_refine_apply(text, &out[0], which, "사람", small, sizeof(small)) == MALMOI_LIMIT);
    CHECK(malmoi_refine_apply(text, &out[0], which, "", small, sizeof(small)) == MALMOI_ARGUMENT);
    CHECK(malmoi_refine_scan(NULL, fake_exists, NULL, NULL, out, 2, &n) == MALMOI_ARGUMENT);
    CHECK(malmoi_refine_scan(text, NULL, NULL, NULL, out, 2, &n) == MALMOI_ARGUMENT);
    CHECK(malmoi_refine_scan(text, fake_exists, NULL, NULL, out, 2, NULL) == MALMOI_ARGUMENT);
}

/* 9. capacity보다 반복이 많으면 많이 나온 것부터 capacity개만 */
static void test_capacity(void) {
    MalmoiRepeat out[1];
    size_t n = 0;
    CHECK(malmoi_refine_scan("친구 친구 사람 사람 사람", fake_exists, NULL, NULL, out, 1, &n) == MALMOI_OK);
    CHECK(n == 1 && !strcmp(out[0].word, "사람"));
}

int main(void) {
    test_counts_with_particles();
    test_spans();
    test_whole_word_first();
    test_long_particle_first();
    test_min_syllables();
    test_ignores();
    test_fix_particle();
    test_apply();
    test_is_meaning();
    test_errors();
    test_capacity();
    if (failures) {
        fprintf(stderr, "%d check(s) failed\n", failures);
        return 1;
    }
    puts("refine tests passed (11 tests)");
    return 0;
}
