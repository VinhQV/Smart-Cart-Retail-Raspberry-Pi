# V1 model card

## Purpose

`best_4.tflite` is the frozen TensorFlow Lite inference model used by Smart Cart Retail Raspberry Pi Version 1. Inference runs locally on the Raspberry Pi; product decisions are then sent to the backend.

## Contract

- Input size used by the V1 runner: 416 × 416
- Runtime: LiteRT (`ai-edge-litert`)
- Product mapping: `../ai_10products_mapping.json`
- V2 full-cart ADD threshold: `0.90` across three stable camera-0 samples
- V2 rim-camera REMOVE threshold: `0.80`; at least two hand-held detections on the outward passage
- The V1 `0.85`/one-frame values apply only to the legacy V1 runner

The model recognizes the trained product classes and a hand class. A class name is not itself a barcode: the backend catalog and mapping file resolve an AI class to an active product SKU.

## Intended use

Indoor research prototype with a fixed overhead USB camera and controlled cart region. It is not intended for safety-critical use, biometric identification or unsupervised commercial deployment.

## Known limitations

- Accuracy can fall under occlusion, glare, motion blur or major lighting changes.
- Two active barcodes mapped to one AI class can make AI-only add ambiguous.
- A visual detection does not guarantee an add if the backend rejects the event or the network is unavailable.
- The model was validated for the V1 catalog only; unseen packaging requires new data and evaluation.

## Reproducibility record still required

Before publishing the research release, add the training dataset version, split policy, class counts, augmentation settings, training framework version, evaluation metrics and model conversion command. Do not upload private/raw datasets unless their license and consent allow it.
