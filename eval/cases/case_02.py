def moving_average(values, window):
    if window <= 0:
        raise ValueError("window 必须为正数")
    result = []
    for i in range(len(values) - window + 1):
        chunk = values[i:i + window]
        result.append(sum(chunk) / window)
    return result


def find_local_maxima(values):
    peaks = []
    for i in range(1, len(values)):
        if values[i] > values[i - 1] and values[i] > values[i + 1]:
            peaks.append(i)
    return peaks


def normalize(values):
    total = sum(values)
    return [v / total for v in values]
