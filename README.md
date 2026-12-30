# Bidirectional-Mapping-Between-EEG-Signals-and-Music-using-Neural-Data

A bidirectional PyTorch framework for cross-subject EEG-to-emotion decoding and conditional EEG synthesis on 2-channel 250 Hz recordings (ZBRA-Music dataset). The forward pipeline uses EEG-DINO with hybrid 1D-Conv/FFT patch embeddings evaluated under LOSO-CV across 44 subjects, while the reverse pipeline reconstructs 30-second EEG waveforms from continuous Valence/Arousal or audio latents via transposed 1D convolutions, inverse real FFT, and cycle-consistency regularization.
