#ifndef MALMOI_REFINE_H
#define MALMOI_REFINE_H
#include "malmoi.h"
#ifdef __cplusplus
extern "C" {
#endif

/* 반복 표현 다듬기: 한 단락에서 여러 번 나온 단어를 찾고,
 * 비슷한 단어를 추천하고, 고른 단어로 바꿔 줘요. */

#define MALMOI_REFINE_TEXT_MAX 8192        /* 입력 최대 바이트 */
#define MALMOI_REFINE_WORD_MAX 64          /* 단어 하나 최대 바이트 */
#define MALMOI_REFINE_MAX_SPANS 32         /* 단어마다 기억하는 위치 수 */
#define MALMOI_REFINE_MAX_SUGGESTIONS 8    /* 단어마다 최대 추천 수 */
#define MALMOI_REFINE_DEFINITION_MAX 160   /* 화면에 보일 뜻풀이 최대 바이트 */

typedef struct {
    size_t start;    /* 단어가 시작하는 바이트 위치 */
    size_t length;   /* 단어 바이트 길이 (조사 제외) */
    size_t tail;     /* 바로 뒤에 붙은 조사 바이트 길이 (없으면 0) */
} MalmoiSpan;

typedef struct {
    char word[MALMOI_REFINE_WORD_MAX];   /* 사전에 있는 형태 (예: 사람) */
    size_t count;                        /* 나온 횟수 */
    MalmoiSpan spans[MALMOI_REFINE_MAX_SPANS];
    size_t span_count;                   /* spans에 담은 수, count보다 작을 수 있음 */
    char suggestions[MALMOI_REFINE_MAX_SUGGESTIONS][MALMOI_REFINE_WORD_MAX];
    float scores[MALMOI_REFINE_MAX_SUGGESTIONS];
    size_t suggestion_count;
} MalmoiRepeat;

typedef struct {
    size_t min_count;      /* 이 횟수 이상 나오면 반복 (기본 2) */
    size_t min_syllables;  /* 이 글자 수 이상인 단어만 (기본 2, '것' '수' 제외) */
    size_t suggestions;    /* 단어마다 추천 수 (기본 5) */
} MalmoiRefineOptions;

/* 단어의 뜻 하나 (뜻 고르기 화면용) */
typedef struct {
    int64_t sense_id;                              /* 사전 뜻 번호 */
    char definition[MALMOI_REFINE_DEFINITION_MAX]; /* 뜻풀이 (길면 잘라서 ...) */
} MalmoiMeaning;

/* 단어가 사전에 있으면 1, 없으면 0을 돌려주는 함수 */
typedef int (*MalmoiWordExists)(void *userdata, const char *word);

void malmoi_refine_default_options(MalmoiRefineOptions *options);

/* text에서 반복 단어를 찾아 많이 나온 순서로 out에 담고, 추천 단어도 채워요.
 * 한글 어절만 보고, 끝에 붙은 조사(이, 가, 을, 를, 에서 ...)는 떼고 비교해요.
 * 반복이 capacity개보다 많으면 앞의 capacity개만 담아요. */
int malmoi_refine_find(const Malmoi *engine, const char *text,
                       const MalmoiRefineOptions *options,
                       MalmoiRepeat *out, size_t capacity, size_t *count);

/* find와 같지만 사전 확인 함수를 직접 받고, 추천은 채우지 않아요 (테스트용). */
int malmoi_refine_scan(const char *text, MalmoiWordExists exists, void *userdata,
                       const MalmoiRefineOptions *options,
                       MalmoiRepeat *out, size_t capacity, size_t *count);

/* repeat의 위치 중 which[i]가 0이 아닌 곳을 replacement로 바꾼 글을 out에 써요.
 * 뒤에 붙은 조사는 새 단어의 받침에 맞게 고쳐요 (사람이 -> 친구가).
 * which는 span_count개짜리 배열이에요. */
int malmoi_refine_apply(const char *text, const MalmoiRepeat *repeat,
                        const unsigned char *which, const char *replacement,
                        char *out, size_t capacity);

/* 고를 만한 뜻인가? 방언·옛말·북한어, 노래·영화·그림 같은 작품 제목,
 * 지역 이름(○○에 있는 면/리/동), 은어처럼 글을 쓸 때 뜻하지 않았을 뜻이면 0. */
int malmoi_refine_is_meaning(const char *word, const char *definition);

/* word의 뜻 중 고를 만한 뜻만 사전 순서대로 out에 담아요.
 * 뜻 목록이 없는 예전 벡터 엔진에서는 MALMOI_UNSUPPORTED를 돌려줘요. */
int malmoi_refine_meanings(const Malmoi *engine, const char *word,
                           MalmoiMeaning *out, size_t capacity, size_t *count);

/* repeat->word의 추천 단어를 최대 k개 새로 채워요.
 * sense_id가 0 이상이면 그 뜻에 가까운 단어를, -1이면 단어 전체 기준으로 찾아요. */
int malmoi_refine_suggest(const Malmoi *engine, MalmoiRepeat *repeat,
                          int64_t sense_id, size_t k);

/* 조사를 단어 받침에 맞게 골라요. 예: ("사과", "을") -> "를",
 * ("물", "으로") -> "로". 바꿀 필요가 없으면 particle을 그대로 돌려줘요. */
const char *malmoi_refine_fix_particle(const char *word, const char *particle);

#ifdef __cplusplus
}
#endif
#endif
