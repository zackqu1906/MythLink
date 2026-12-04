#ifndef MYTHLINK_WALK_MODEL_H
#define MYTHLINK_WALK_MODEL_H

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

enum { WALK_SAMPLE_RATE_HZ = 50, WALK_WINDOW_SAMPLES = 250, WALK_AXES = 3 };
/* The production host compares a promoted score to this double threshold. */
#define WALK_THRESHOLD 0.83

typedef struct {
    float real;
    float imag;
} walk_complex;

/* Caller-owned scratch. No initialization required. Give concurrent calls
 * separate workspaces. Keep this off a small firmware thread stack. */
typedef struct {
    float signal[WALK_WINDOW_SAMPLES];
    walk_complex fft[WALK_WINDOW_SAMPLES / 2];
    float features[123];
    float axis_correlation[10][3];
} walk_workspace;

/* Exactly 250 consecutive, oldest-first xyz frames at 50 Hz, 2048 counts/g.
 * Both pointers must be valid. Returns the walking score in [0, 1]. */
float walk_score(walk_workspace *work, const int16_t raw[WALK_WINDOW_SAMPLES][WALK_AXES]);

#ifdef __cplusplus
}
#endif
#endif
