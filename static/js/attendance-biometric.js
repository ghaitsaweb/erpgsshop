(() => {
  'use strict';

  const root = document.querySelector('[data-attendance-biometric]');
  if (!root) return;

  const mode = root.dataset.mode;
  const form = document.querySelector('#attendance-biometric-form');
  const video = root.querySelector('[data-face-video]');
  const canvas = root.querySelector('[data-face-canvas]');
  const submit = root.querySelector('[data-biometric-submit]');
  const faceStatus = root.querySelector('[data-face-status]');
  const gpsStatus = root.querySelector('[data-gps-status]');
  const errorBox = root.querySelector('[data-biometric-error]');
  const consent = root.querySelector('[data-biometric-consent]');
  const fields = {
    image: root.querySelector('[data-face-image]'),
    descriptor: root.querySelector('[data-face-descriptor]'),
    latitude: root.querySelector('[data-gps-latitude]'),
    longitude: root.querySelector('[data-gps-longitude]'),
    accuracy: root.querySelector('[data-gps-accuracy]'),
    device: root.querySelector('[data-device-identifier]'),
  };
  let cameraReady = false;
  let modelsReady = false;
  let gpsReady = mode !== 'punch';
  let stream = null;
  let watchId = null;

  const DETECTION_ATTEMPTS = 5;
  const DETECTION_RETRY_DELAY_MS = 240;
  const DETECTION_SCORE_THRESHOLDS = [0.5, 0.5, 0.45, 0.45, 0.4];

  const showError = (message) => {
    errorBox.textContent = message;
    errorBox.hidden = false;
  };

  const clearError = () => {
    errorBox.textContent = '';
    errorBox.hidden = true;
  };

  const refreshButton = () => {
    submit.disabled = !(cameraReady && modelsReady && gpsReady && (!consent || consent.checked));
  };

  const deviceId = () => {
    const key = 'gsshop-attendance-device-id';
    let value = window.localStorage.getItem(key);
    if (!value) {
      value = window.crypto && window.crypto.randomUUID
        ? window.crypto.randomUUID()
        : `browser-${Date.now()}-${Math.random().toString(16).slice(2)}`;
      window.localStorage.setItem(key, value);
    }
    return value;
  };

  fields.device.value = deviceId();
  if (consent) consent.addEventListener('change', refreshButton);

  const loadModels = async () => {
    if (!window.faceapi) throw new Error('Face recognition library could not be loaded.');
    const base = root.dataset.modelBase;
    await Promise.all([
      window.faceapi.nets.tinyFaceDetector.loadFromUri(base),
      window.faceapi.nets.faceLandmark68Net.loadFromUri(base),
      window.faceapi.nets.faceRecognitionNet.loadFromUri(base),
    ]);
    modelsReady = true;
    faceStatus.textContent = cameraReady ? 'Camera ready' : 'Face engine ready';
    refreshButton();
  };

  const startCamera = async () => {
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      throw new Error('Camera access requires HTTPS or localhost and a supported browser.');
    }
    stream = await navigator.mediaDevices.getUserMedia({
      video: { facingMode: 'user', width: { ideal: 720 }, height: { ideal: 720 } },
      audio: false,
    });
    video.srcObject = stream;
    await video.play();
    cameraReady = true;
    faceStatus.textContent = modelsReady ? 'Camera ready' : 'Loading face engine…';
    refreshButton();
  };

  const startGps = () => {
    if (mode !== 'punch') return;
    if (!navigator.geolocation) {
      showError('This browser does not provide GPS location.');
      gpsStatus.textContent = 'GPS unavailable';
      return;
    }
    watchId = navigator.geolocation.watchPosition(
      (position) => {
        const rawAccuracy = Number(position.coords.accuracy);
        const accuracy = Number.isFinite(rawAccuracy) && rawAccuracy >= 0 ? rawAccuracy : 0;
        fields.latitude.value = String(position.coords.latitude);
        fields.longitude.value = String(position.coords.longitude);
        fields.accuracy.value = String(accuracy);
        gpsReady = true;
        gpsStatus.textContent = `${position.coords.latitude.toFixed(5)}, ${position.coords.longitude.toFixed(5)} · accuracy ±${Math.round(accuracy)} m`;
        clearError();
        refreshButton();
      },
      (error) => {
        gpsReady = false;
        gpsStatus.textContent = 'GPS permission or signal unavailable';
        showError(error.message || 'Enable location permission and try again.');
        refreshButton();
      },
      { enableHighAccuracy: true, timeout: 20000, maximumAge: 5000 },
    );
  };

  const waitForNextFrame = () => new Promise((resolve) => {
    if (typeof video.requestVideoFrameCallback === 'function') {
      video.requestVideoFrameCallback(() => resolve());
      return;
    }
    window.requestAnimationFrame(() => window.requestAnimationFrame(resolve));
  });

  const wait = (milliseconds) => new Promise((resolve) => {
    window.setTimeout(resolve, milliseconds);
  });

  const snapshotFrame = () => {
    if (video.readyState < HTMLMediaElement.HAVE_CURRENT_DATA || !video.videoWidth || !video.videoHeight) {
      throw new Error('Camera is not ready yet. Keep your face inside the frame and try again.');
    }

    const size = 480;
    canvas.width = size;
    canvas.height = size;
    const context = canvas.getContext('2d');
    if (!context) throw new Error('Camera frame could not be captured. Try again.');

    const sourceSize = Math.min(video.videoWidth, video.videoHeight);
    const sourceX = (video.videoWidth - sourceSize) / 2;
    const sourceY = (video.videoHeight - sourceSize) / 2;
    context.drawImage(video, sourceX, sourceY, sourceSize, sourceSize, 0, 0, size, size);
    return canvas;
  };

  const detectFaceAcrossFrames = async () => {
    let multipleFacesSeen = false;

    for (let attempt = 0; attempt < DETECTION_ATTEMPTS; attempt += 1) {
      await waitForNextFrame();
      const frame = snapshotFrame();
      const options = new window.faceapi.TinyFaceDetectorOptions({
        inputSize: 416,
        // This controls detector confidence only. Identity matching still uses
        // the configured server-side face-similarity policy.
        scoreThreshold: DETECTION_SCORE_THRESHOLDS[attempt],
      });
      const detections = await window.faceapi
        .detectAllFaces(frame, options)
        .withFaceLandmarks()
        .withFaceDescriptors();

      if (detections.length === 1 && detections[0].descriptor) {
        return {
          descriptor: detections[0].descriptor,
          image: frame.toDataURL('image/jpeg', 0.86),
        };
      }
      if (detections.length > 1) multipleFacesSeen = true;

      if (attempt < DETECTION_ATTEMPTS - 1) {
        faceStatus.textContent = `Face not clear, retrying… (${attempt + 1}/${DETECTION_ATTEMPTS})`;
        await wait(DETECTION_RETRY_DELAY_MS);
      }
    }

    if (multipleFacesSeen) {
      throw new Error('More than one face detected. Keep only your face inside the frame and try again.');
    }
    throw new Error('No face detected after several frames. Look straight at the camera, use sufficient light, and try again.');
  };

  const capture = async () => {
    clearError();
    submit.disabled = true;
    submit.textContent = 'Scanning…';
    faceStatus.textContent = 'Scanning face…';
    try {
      const result = await detectFaceAcrossFrames();
      fields.image.value = result.image;
      fields.descriptor.value = JSON.stringify(Array.from(result.descriptor));
      faceStatus.textContent = 'Face captured';
      form.submit();
    } catch (error) {
      showError(error.message || 'Face verification failed.');
      faceStatus.textContent = 'Camera ready';
      submit.textContent = mode === 'enroll' ? 'Capture & Register Face' : 'Verify & Record Attendance';
      refreshButton();
    }
  };

  submit.addEventListener('click', capture);
  Promise.all([loadModels(), startCamera()]).catch((error) => {
    faceStatus.textContent = 'Camera unavailable';
    showError(error.message || 'Camera initialization failed.');
    refreshButton();
  });
  startGps();

  window.addEventListener('beforeunload', () => {
    if (stream) stream.getTracks().forEach((track) => track.stop());
    if (watchId !== null && navigator.geolocation) navigator.geolocation.clearWatch(watchId);
  });
})();
