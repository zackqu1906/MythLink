/* Optional board/host smoke test. Return 0 on success, 1 or 2 for the
 * failing window. Static test buffers are only linked into the test build. */
#include "walk_model.h"

static int triangle(int sample)
{
    int phase = sample % 30 - 15;
    return phase < 0 ? -phase : phase;
}

int main(void)
{
    static int16_t raw[WALK_WINDOW_SAMPLES][WALK_AXES];
    static walk_workspace work;
    const int16_t (*window)[WALK_AXES] = (const int16_t (*)[WALK_AXES])raw;
    for (int i = 0; i < WALK_WINDOW_SAMPLES; ++i) {
        raw[i][0] = 123;
        raw[i][1] = -422;
        raw[i][2] = 1963;
    }
    float score = walk_score(&work, window);
    if (!(score >= 0.06161712f - 1e-4f && score <= 0.06161712f + 1e-4f)) return 1;

    for (int i = 0; i < WALK_WINDOW_SAMPLES; ++i) {
        raw[i][0] = (int16_t)(100 * (triangle(i) - 7));
        raw[i][1] = 0;
        raw[i][2] = (int16_t)(2048 + 100 * (2 * triangle(i + 5) - 15));
    }
    score = walk_score(&work, window);
    if (!(score >= 0.97195488f - 1e-4f && score <= 0.97195488f + 1e-4f)) return 2;
    return 0;
}
