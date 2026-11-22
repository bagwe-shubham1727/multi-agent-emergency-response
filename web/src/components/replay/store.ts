import { create } from "zustand";

// Playback state shared by the scrubber, the map and the trail.
type Playback = {
  t: number;
  playing: boolean;
  speed: 1 | 4;
  setT: (t: number) => void;
  setPlaying: (playing: boolean) => void;
  setSpeed: (speed: 1 | 4) => void;
};

export const usePlayback = create<Playback>((set) => ({
  t: 0,
  playing: false,
  speed: 1,
  setT: (t) => set({ t }),
  setPlaying: (playing) => set({ playing }),
  setSpeed: (speed) => set({ speed }),
}));
