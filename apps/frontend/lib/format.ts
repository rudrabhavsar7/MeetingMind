/** A length of time as people say it: "45s", "1m 30s", "25m", "1h 5m". Seconds are dropped from 10 minutes on. */
export function formatDuration(totalSeconds: number): string {
  const seconds = Math.round(totalSeconds);
  if (seconds < 60) return `${seconds}s`;
  if (seconds < 600) {
    const rest = seconds % 60;
    return rest ? `${Math.floor(seconds / 60)}m ${rest}s` : `${seconds / 60}m`;
  }
  const minutes = Math.round(seconds / 60);
  if (minutes < 60) return `${minutes}m`;
  return `${Math.floor(minutes / 60)}h ${minutes % 60}m`;
}

// Diarization tags ("SPEAKER_00") read as "Speaker 1". With only one speaker (also the case when
// diarization is off) a number would tell the reader nothing, so there is no label.
export function speakerTagLabel(tag: string, severalSpeakers: boolean): string | null {
  const match = /^SPEAKER_(\d+)$/.exec(tag);
  if (!match) return tag;
  return severalSpeakers ? `Speaker ${Number(match[1]) + 1}` : null;
}
