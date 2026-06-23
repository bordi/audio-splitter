import os
import re
import subprocess
import sys
import time

# --- CONFIGURATION ---
SOURCE_DIR = "source"
OUTPUT_DIR = "output"
TARGET_FILENAME = "source.m4a"  # Place this file inside the 'source' folder

MAX_CHUNK_LENGTH = 600.0  # 10 minutes hard cap in seconds
NOISE_DB = -35            # Silence threshold (dB)
MIN_SILENCE_LEN = 1     # Minimum length of pause (seconds)
# ---------------------

def setup_directories():
    """Ensures source and output directories exist."""
    os.makedirs(SOURCE_DIR, exist_ok=True)
    os.makedirs(OUTPUT_DIR, exist_ok=True)

def get_audio_duration(file_path):
    """Gets the total duration of the audio file using ffprobe."""
    cmd = [
        'ffprobe', '-v', 'error',
        '-show_entries', 'format=duration',
        '-of', 'default=noprint_wrappers=1:nokey=1',
        file_path
    ]
    result = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if result.returncode != 0:
        print(f"Error reading file info: {result.stderr}")
        sys.exit(1)
    return float(result.stdout.strip())

def detect_silence_moments(file_path, noise_threshold, silence_duration):
    """Uses FFmpeg's silencedetect filter to find gaps."""
    print(f"\n[Scanning] Analyzing audio waveforms for silences (Threshold: {noise_threshold}dB)...")

    cmd = [
        'ffmpeg', '-i', file_path,
        '-af', f'silencedetect=noise={noise_threshold}dB:d={silence_duration}',
        '-f', 'null', '-'
    ]

    result = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    stderr = result.stderr

    silences = []
    current_start = None

    for line in stderr.split('\n'):
        if 'silence_start' in line:
            match = re.search(r"silence_start: (\d+\.?\d*)", line)
            if match:
                current_start = float(match.group(1))
        elif 'silence_end' in line:
            match_end = re.search(r"silence_end: (\d+\.?\d*)", line)
            if match_end and current_start is not None:
                end = float(match_end.group(1))
                silences.append({
                    'start': current_start,
                    'end': end,
                    'mid': (current_start + end) / 2
                })
                current_start = None

    print(f"[Scan Complete] Found {len(silences)} silent moments.")
    return silences

def calculate_smart_splits(silences, total_duration, max_chunk_len):
    """Calculates chunk timestamps using silences as split points."""
    print("\n[Calculating] Mapping timeline to split segments...")
    splits = []
    chunk_start = 0.0

    while chunk_start < total_duration:
        target_end = chunk_start + max_chunk_len
        if target_end >= total_duration:
            splits.append((chunk_start, total_duration))
            break

        valid_silences = [s for s in silences if chunk_start < s['mid'] <= target_end]

        if valid_silences:
            best_silence = valid_silences[-1]
            split_point = best_silence['mid']
        else:
            split_point = target_end
            print(f"  ! Warning: No silence found between {chunk_start}s and {target_end}s. Forcing hard cut.")

        splits.append((chunk_start, split_point))
        chunk_start = split_point

    return splits

def slice_audio_chunks(input_path, splits):
    """Executes the split commands using fast stream copying into the output folder."""
    filename_w_ext = os.path.basename(input_path)
    base_name, ext = os.path.splitext(filename_w_ext)

    print(f"\n[Slicing] Cutting audio into {len(splits)} chunks...")

    for i, (start, end) in enumerate(splits):
        output_filename = f"{base_name}_chunk_{i+1:03d}{ext}"
        output_path = os.path.join(OUTPUT_DIR, output_filename)
        duration = end - start

        cmd = [
            'ffmpeg', '-y',
            '-ss', str(start),
            '-t', str(duration),
            '-i', input_path,
            '-c:a', 'copy',
            output_path
        ]

        subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        print(f"  -> Created {output_path} [{start:.2f}s to {end:.2f}s] ({duration:.2f}s)")

if __name__ == "__main__":
    setup_directories()
    input_file_path = os.path.join(SOURCE_DIR, TARGET_FILENAME)

    if not os.path.exists(input_file_path):
        print(f"Error: Target file '{TARGET_FILENAME}' not found inside the '{SOURCE_DIR}/' directory.")
        print(f"Please drop your audio file into '{os.path.abspath(SOURCE_DIR)}' and run again.")
        sys.exit(1)

    # Start total pipeline timer
    pipeline_start = time.perf_counter()

    # --- STEP 1: Metadata Inspection ---
    step_start = time.perf_counter()
    total_len = get_audio_duration(input_file_path)
    step_duration = time.perf_counter() - step_start
    print(f"Target File: {input_file_path} | Length: {total_len:.2f}s (~{total_len/60:.1f} mins)")
    print(f">>> LOG: Step 1 (Metadata Inspection) took: {step_duration:.4f} seconds")

    # --- STEP 2: Silence Mapping ---
    step_start = time.perf_counter()
    detected_gaps = detect_silence_moments(input_file_path, noise_threshold=NOISE_DB, silence_duration=MIN_SILENCE_LEN)
    step_duration = time.perf_counter() - step_start
    print(f">>> LOG: Step 2 (Silence Detection Filter) took: {step_duration:.4f} seconds")

    # --- STEP 3: Timeline Calculation ---
    step_start = time.perf_counter()
    chunk_segments = calculate_smart_splits(detected_gaps, total_len, MAX_CHUNK_LENGTH)
    step_duration = time.perf_counter() - step_start
    print(f">>> LOG: Step 3 (Split Mapping Math) took: {step_duration:.4f} seconds")

    # --- STEP 4: Physical Cutting ---
    step_start = time.perf_counter()
    slice_audio_chunks(input_file_path, chunk_segments)
    step_duration = time.perf_counter() - step_start
    print(f">>> LOG: Step 4 (FFmpeg Stream Slicing into output/) took: {step_duration:.4f} seconds")

    # Metrics Summary
    total_pipeline_time = time.perf_counter() - pipeline_start
    print("\n" + "="*60)
    print(f"PERFORMANCE SUMMARY:")
    print(f"Total Local Processing Time: {total_pipeline_time:.4f} seconds")
    print(f"Processing Efficiency: {total_len / total_pipeline_time:.1f}x faster than runtime playback.")
    print("="*60)
