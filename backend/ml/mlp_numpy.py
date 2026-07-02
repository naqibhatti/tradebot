"""Small feed-forward network (numpy only) for classification."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Tuple

import numpy as np


def _relu(x: np.ndarray) -> np.ndarray:
    return np.maximum(0.0, x)


def _softmax(z: np.ndarray) -> np.ndarray:
    z = z - np.max(z, axis=1, keepdims=True)
    e = np.exp(z)
    return e / (np.sum(e, axis=1, keepdims=True) + 1e-12)


@dataclass
class MLPModel:
    """Two-hidden-layer classifier: input -> h1 -> h2 -> logits (K classes)."""

    layer_sizes: List[int] = field(default_factory=lambda: [128, 64, 2])
    weights: List[List[List[float]]] = field(default_factory=list)
    biases: List[List[float]] = field(default_factory=list)
    input_mean: List[float] = field(default_factory=list)
    input_std: List[float] = field(default_factory=list)
    info: Dict = field(default_factory=dict)

    @property
    def is_trained(self) -> bool:
        return bool(self.weights)

    @property
    def num_classes(self) -> int:
        return self.layer_sizes[-1] if self.layer_sizes else 2

    def _init_params(self, input_dim: int) -> None:
        sizes = [input_dim] + self.layer_sizes
        self.weights = []
        self.biases = []
        rng = np.random.default_rng(42)
        for i in range(len(sizes) - 1):
            fan_in = sizes[i]
            fan_out = sizes[i + 1]
            scale = np.sqrt(2.0 / max(1, fan_in))
            w = rng.normal(0, scale, size=(fan_in, fan_out))
            b = np.zeros(fan_out)
            self.weights.append(w.tolist())
            self.biases.append(b.tolist())

    def _normalize(self, X: np.ndarray) -> np.ndarray:
        mean = np.array(self.input_mean, dtype=float)
        std = np.array(self.input_std, dtype=float)
        std = np.where(std == 0, 1.0, std)
        return (X - mean) / std

    def _forward(self, X: np.ndarray) -> Tuple[np.ndarray, List[np.ndarray], List[np.ndarray]]:
        activations = [X]
        pre_acts: List[np.ndarray] = []
        a = X
        for i, (w, b) in enumerate(zip(self.weights, self.biases)):
            w_arr = np.array(w, dtype=float)
            b_arr = np.array(b, dtype=float)
            z = a.dot(w_arr) + b_arr
            pre_acts.append(z)
            if i < len(self.weights) - 1:
                a = _relu(z)
            else:
                a = z
            activations.append(a)
        return activations[-1], activations, pre_acts

    def predict_proba(self, X: np.ndarray) -> np.ndarray:
        """Return class probabilities, shape (n_samples, num_classes)."""
        if not self.is_trained or len(X) == 0:
            k = self.num_classes
            return np.full((len(X), k), 1.0 / max(1, k))
        Xn = self._normalize(X)
        logits, _, _ = self._forward(Xn)
        return _softmax(logits)

    def predict_proba_up(self, X: np.ndarray) -> np.ndarray:
        """Legacy binary helper: P(class 1) for 2-class models."""
        probs = self.predict_proba(X)
        if probs.shape[1] == 2:
            return probs[:, 1]
        return np.full(len(X), 0.5)

    def fit(
        self,
        X: np.ndarray,
        y: np.ndarray,
        *,
        epochs: int = 40,
        batch_size: int = 512,
        learning_rate: float = 0.001,
        val_split: float = 0.2,
    ) -> Dict:
        if len(y) < 100:
            raise ValueError(f"Need at least 100 samples, got {len(y)}")

        y = y.astype(int)
        n_classes = self.num_classes
        split = max(1, int(len(y) * (1.0 - val_split)))
        X_train, y_train = X[:split], y[:split]
        X_val, y_val = X[split:], y[split:]

        self.input_mean = X_train.mean(axis=0).tolist()
        self.input_std = X_train.std(axis=0).tolist()
        X_train_n = self._normalize(X_train)
        X_val_n = self._normalize(X_val) if len(X_val) else X_val

        if not self.weights:
            self._init_params(X.shape[1])

        counts = np.bincount(y_train, minlength=n_classes).astype(float)
        counts = np.where(counts == 0, 1.0, counts)
        class_w = len(y_train) / (n_classes * counts)

        n_layers = len(self.weights)
        m_w = [np.zeros_like(np.array(w, dtype=float)) for w in self.weights]
        v_w = [np.zeros_like(np.array(w, dtype=float)) for w in self.weights]
        m_b = [np.zeros_like(np.array(b, dtype=float)) for b in self.biases]
        v_b = [np.zeros_like(np.array(b, dtype=float)) for b in self.biases]
        beta1, beta2, eps = 0.9, 0.999, 1e-8
        t_step = 0

        best_val = -1.0
        best_state = None

        for _epoch in range(epochs):
            idx = np.random.permutation(len(y_train))
            for start in range(0, len(y_train), batch_size):
                t_step += 1
                batch_idx = idx[start : start + batch_size]
                xb = X_train_n[batch_idx]
                yb = y_train[batch_idx]
                sw = class_w[yb]

                logits, acts, pre = self._forward(xb)
                probs = _softmax(logits)
                y_oh = np.zeros((len(yb), n_classes), dtype=float)
                y_oh[np.arange(len(yb)), yb] = 1.0
                diff = (probs - y_oh) * sw[:, None]
                grad_logits = diff / len(yb)

                grad_a = grad_logits
                grad_w: List[np.ndarray] = [np.zeros_like(np.array(w, dtype=float)) for w in self.weights]
                grad_b: List[np.ndarray] = [np.zeros_like(np.array(b, dtype=float)) for b in self.biases]

                for li in range(n_layers - 1, -1, -1):
                    grad_w[li] = acts[li].T.dot(grad_a) + 0.0001 * np.array(self.weights[li], dtype=float)
                    grad_b[li] = grad_a.sum(axis=0)
                    if li > 0:
                        grad_a = grad_a.dot(np.array(self.weights[li], dtype=float).T)
                        grad_a = grad_a * (pre[li - 1] > 0)

                for li in range(n_layers):
                    m_w[li] = beta1 * m_w[li] + (1 - beta1) * grad_w[li]
                    v_w[li] = beta2 * v_w[li] + (1 - beta2) * (grad_w[li] ** 2)
                    m_b[li] = beta1 * m_b[li] + (1 - beta1) * grad_b[li]
                    v_b[li] = beta2 * v_b[li] + (1 - beta2) * (grad_b[li] ** 2)
                    mw_hat = m_w[li] / (1 - beta1 ** t_step)
                    vw_hat = v_w[li] / (1 - beta2 ** t_step)
                    mb_hat = m_b[li] / (1 - beta1 ** t_step)
                    vb_hat = v_b[li] / (1 - beta2 ** t_step)
                    w_arr = np.array(self.weights[li], dtype=float)
                    b_arr = np.array(self.biases[li], dtype=float)
                    w_arr -= learning_rate * mw_hat / (np.sqrt(vw_hat) + eps)
                    b_arr -= learning_rate * mb_hat / (np.sqrt(vb_hat) + eps)
                    self.weights[li] = w_arr.tolist()
                    self.biases[li] = b_arr.tolist()

            if len(X_val_n):
                val_acc = self._accuracy(X_val_n, y_val)
                if val_acc >= best_val:
                    best_val = val_acc
                    best_state = (self.weights, self.biases)

        if best_state:
            self.weights, self.biases = best_state

        train_acc = self._accuracy(X_train_n, y_train)
        val_acc = self._accuracy(X_val_n, y_val) if len(X_val) else train_acc
        return {
            "train_accuracy": round(float(train_acc), 4),
            "val_accuracy": round(float(val_acc), 4),
            "epochs": epochs,
            "samples": int(len(y)),
        }

    def _accuracy(self, Xn: np.ndarray, y: np.ndarray) -> float:
        if len(y) == 0:
            return 0.0
        probs = self.predict_proba(Xn * np.array(self.input_std) + np.array(self.input_mean))
        pred = np.argmax(probs, axis=1)
        return float((pred == y.astype(int)).mean())

    def save_dict(self) -> Dict:
        return {
            "layer_sizes": self.layer_sizes,
            "weights": self.weights,
            "biases": self.biases,
            "input_mean": self.input_mean,
            "input_std": self.input_std,
            "info": self.info,
        }

    @classmethod
    def from_dict(cls, d: Dict) -> "MLPModel":
        m = cls(
            layer_sizes=d.get("layer_sizes", [128, 64, 2]),
            weights=d.get("weights", []),
            biases=d.get("biases", []),
            input_mean=d.get("input_mean", []),
            input_std=d.get("input_std", []),
            info=d.get("info", {}),
        )
        return m
