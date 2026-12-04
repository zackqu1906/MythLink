#include "walk_model.h"

#include <math.h>
#include <string.h>

#include "walk_weights.inc"

enum { N = WALK_WINDOW_SAMPLES, HALF = N / 2 };
enum { AX, AY, AZ, VERTICAL, HORIZONTAL, MAGNITUDE, DYNAMIC_NORM, CHANGE_NORM };

static float mean(const float *x, int count)
{
    /* Sum short groups to limit drift for nearly constant accelerations. */
    float sum = 0.0f;
    for (int i = 0; i < count;) {
        float group = 0.0f;
        int end = i + 8 < count ? i + 8 : count;
        while (i < end) group += x[i++];
        sum += group;
    }
    return sum / (float)count;
}

static float population_std(const float *x, int count, float average)
{
    float squares = 0.0f;
    for (int i = 0; i < count; ++i) {
        float d = x[i] - average;
        squares += d * d;
    }
    return sqrtf(squares / (float)count);
}

static float norm3(float x, float y, float z)
{
    return sqrtf(x * x + y * y + z * z);
}

static walk_complex multiply(walk_complex a, walk_complex b)
{
    walk_complex product = {a.real * b.real - a.imag * b.imag,
                            a.real * b.imag + a.imag * b.real};
    return product;
}

/* Pack even/odd real samples into a 125-point complex FFT (5 x 5 x 5).
 * Digit-reversed input allows all three radix-5 stages to run in place. */
static void windowed_fft(walk_workspace *work)
{
    for (int i = 0; i < HALF; ++i) {
        int j = 2 * (25 * (i % 5) + 5 * ((i / 5) % 5) + i / 25);
        work->fft[i].real = work->signal[j] * hann[j];
        work->fft[i].imag = work->signal[j + 1] * hann[j + 1];
    }
    for (int span = 5; span <= HALF; span *= 5) {
        int stride = span / 5;
        for (int block = 0; block < HALF; block += span) {
            for (int j = 0; j < stride; ++j) {
                walk_complex terms[5];
                for (int t = 0; t < 5; ++t) {
                    terms[t] = multiply(work->fft[block + j + t * stride],
                                        twiddle[t * j * (N / span)]);
                }
                for (int k = 0; k < 5; ++k) {
                    walk_complex sum = terms[0];
                    for (int t = 1; t < 5; ++t) {
                        walk_complex value = multiply(terms[t], twiddle[((t * k) % 5) * (N / 5)]);
                        sum.real += value.real;
                        sum.imag += value.imag;
                    }
                    work->fft[block + j + k * stride] = sum;
                }
            }
        }
    }
}

/* Recover a real FFT bin from the packed FFT and its mirrored conjugate. */
static float bin_power(const walk_complex *fft, int k)
{
    walk_complex a = fft[k % HALF], b = fft[HALF - k];
    walk_complex odd = {0.5f * (a.imag + b.imag), 0.5f * (b.real - a.real)};
    walk_complex rotated = multiply(odd, twiddle[k]);
    float real = 0.5f * (a.real + b.real) + rotated.real;
    float imag = 0.5f * (a.imag - b.imag) + rotated.imag;
    return real * real + imag * imag;
}

/* Feature layout: 15 statistics, 12 quarter-window deviations, 7 x 8
 * spectral features, then 10 x 4 lag correlations. Axis power is pooled. */
static void add_spectrum(walk_workspace *work, int column, float totals[4])
{
    static const int edges[] = {3, 8, 13, 18, 28, 43, 68, HALF + 1};
    windowed_fft(work);
    float total = bin_power(work->fft, 1) + bin_power(work->fft, 2);
    for (int band = 0; band < 7; ++band) {
        float energy = 0.0f;
        for (int k = edges[band]; k < edges[band + 1]; ++k) {
            energy += bin_power(work->fft, k);
        }
        work->features[27 + band * 8 + column] += energy;
        total += energy;
    }
    totals[column] += total;
}

static void add_correlations(walk_workspace *work, int channel, int column)
{
    for (int i = 0; i < 10; ++i) {
        int lag = 5 * (i + 1), length = N - lag;
        float cross = 0.0f, left = 0.0f, right = 0.0f;
        for (int j = 0; j < length; ++j) {
            float a = work->signal[j], b = work->signal[j + lag];
            cross += a * b;
            left += a * a;
            right += b * b;
        }
        cross /= (float)length;
        left /= (float)length;
        right /= (float)length;
        if (channel <= AZ) {
            float *axis = work->axis_correlation[i];
            axis[0] += cross;
            axis[1] += left;
            axis[2] += right;
            if (channel != AZ) continue;
            cross = axis[0];
            left = axis[1];
            right = axis[2];
        }
        work->features[83 + i * 4 + column] = cross / sqrtf(fmaxf(left * right, 1e-12f));
    }
}

static void gravity_frame(const int16_t raw[][3], float gravity[3], float direction[3])
{
    for (int axis = 0; axis < 3; ++axis) {
        int32_t sum = 0;
        for (int i = 0; i < N; ++i) sum += raw[i][axis];
        gravity[axis] = (float)sum / (2048.0f * N);
    }
    float length = fmaxf(norm3(gravity[0], gravity[1], gravity[2]), 1e-5f);
    for (int axis = 0; axis < 3; ++axis) direction[axis] = gravity[axis] / length;
}

static void motion_signal(float *signal, const int16_t raw[][3], int channel,
                          const float gravity[3], const float direction[3])
{
    const float scale = 1.0f / 2048.0f;
    for (int i = 0; i < N; ++i) {
        if (channel <= AZ) {
            signal[i] = raw[i][channel] * scale - gravity[channel];
        } else if (channel == CHANGE_NORM) {
            if (i > 0) {
                signal[i - 1] = norm3((raw[i][0] - raw[i - 1][0]) * scale,
                                      (raw[i][1] - raw[i - 1][1]) * scale,
                                      (raw[i][2] - raw[i - 1][2]) * scale);
            }
        } else {
            float x = raw[i][0] * scale, y = raw[i][1] * scale, z = raw[i][2] * scale;
            if (channel == MAGNITUDE) {
                signal[i] = norm3(x, y, z);
            } else {
                x -= gravity[0];
                y -= gravity[1];
                z -= gravity[2];
                float v = x * direction[0] + y * direction[1] + z * direction[2];
                if (channel == VERTICAL) signal[i] = v;
                else if (channel == DYNAMIC_NORM) signal[i] = norm3(x, y, z);
                else signal[i] = norm3(x - v * direction[0], y - v * direction[1], z - v * direction[2]);
            }
        }
    }
}

static void motion_features(walk_workspace *work, const int16_t raw[][3])
{
    float gravity[3], direction[3], totals[4] = {0};
    gravity_frame(raw, gravity, direction);
    memset(work->features, 0, sizeof(work->features));
    memset(work->axis_correlation, 0, sizeof(work->axis_correlation));
    for (int channel = AX; channel <= CHANGE_NORM; ++channel) {
        motion_signal(work->signal, raw, channel, gravity, direction);
        int length = channel == CHANGE_NORM ? N - 1 : N;
        float average = mean(work->signal, length);
        if (channel >= VERTICAL) {
            int base = (channel - VERTICAL) * 3;
            float peak = 0.0f;
            for (int i = 0; i < length; ++i) peak = fmaxf(peak, fabsf(work->signal[i]));
            work->features[base] = average;
            work->features[base + 1] = population_std(work->signal, length, average);
            work->features[base + 2] = peak;
        }
        if (channel > MAGNITUDE) continue;
        if (channel >= VERTICAL) {
            for (int q = 0; q < 4; ++q) {
                int start = q * N / 4, count = (q + 1) * N / 4 - start;
                const float *segment = &work->signal[start];
                work->features[15 + (channel - VERTICAL) * 4 + q] =
                    population_std(segment, count, mean(segment, count));
            }
        }
        for (int i = 0; i < length; ++i) work->signal[i] -= average;
        int column = channel <= AZ ? 0 : channel - AZ;
        add_correlations(work, channel, column);
        add_spectrum(work, column, totals);
    }
    for (int band = 0; band < 7; ++band) {
        for (int col = 0; col < 4; ++col) {
            int base = 27 + band * 8 + col;
            float energy = work->features[base];
            work->features[base + 4] = energy / fmaxf(totals[col], 1e-8f);
            work->features[base] = log1pf(energy * 0.16f);
        }
    }
}

/* The exporter stores finite IEEE binary16 values. Widen only the weight
 * being used, so the dot product and its accumulator stay in FP32. */
static inline float load_weight(uint16_t bits)
{
#if defined(__ARM_FP16_FORMAT_IEEE)
    __fp16 weight;
    memcpy(&weight, &bits, sizeof(bits));
    return (float)weight;
#else
    int exponent = (bits >> 10) & 31;
    int fraction = bits & 1023;
    float magnitude = exponent ? ldexpf((float)(1024 + fraction), exponent - 25)
                               : (float)fraction * 0x1p-24f;
    return (bits & 0x8000) ? -magnitude : magnitude;
#endif
}

static void linear(const float *input, int inputs, float *output, int outputs,
                   const uint16_t *weights, const float *bias)
{
    for (int i = 0; i < outputs; ++i) {
        float sum = bias[i];
        for (int j = 0; j < inputs; ++j) sum += input[j] * load_weight(*weights++);
        output[i] = sum;
    }
}

static float silu(float x)
{
    return x / (1.0f + expf(-x));
}

float walk_score(walk_workspace *work, const int16_t raw[WALK_WINDOW_SAMPLES][WALK_AXES])
{
    motion_features(work, raw);
    for (int i = 0; i < 123; ++i) {
        float standardized = (work->features[i] - feature_mean[i]) / feature_std[i];
        work->features[i] = fmaxf(-8.0f, fminf(8.0f, standardized));
    }
    /* The signal buffer is free after feature extraction. */
    float *hidden1 = work->signal, *hidden2 = work->signal + 96;
    linear(work->features, 123, hidden1, 96, linear1_weight, linear1_bias);
    float average = mean(hidden1, 96), squares = 0.0f;
    for (int i = 0; i < 96; ++i) {
        float d = hidden1[i] - average;
        squares += d * d;
    }
    float inv_std = 1.0f / sqrtf(squares / 96.0f + 1e-5f);
    for (int i = 0; i < 96; ++i) {
        hidden1[i] = silu((hidden1[i] - average) * inv_std * norm_gain[i] + norm_bias[i]);
    }
    linear(hidden1, 96, hidden2, 48, linear2_weight, linear2_bias);
    for (int i = 0; i < 48; ++i) hidden2[i] = silu(hidden2[i]);
    float logits[6];
    linear(hidden2, 48, logits, 6, linear3_weight, linear3_bias);
    float maximum = logits[0], denominator = 0.0f;
    for (int i = 1; i < 6; ++i) maximum = fmaxf(maximum, logits[i]);
    for (int i = 0; i < 6; ++i) {
        logits[i] = expf(logits[i] - maximum);
        denominator += logits[i];
    }
    return logits[0] / denominator;
}
