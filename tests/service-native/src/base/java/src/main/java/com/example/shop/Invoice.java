package com.example.shop;

public final class Invoice {
    private final int net;

    public Invoice(int net) {
        this.net = net;
    }

    public int gross(int rate) {
        if (rate < 0) {
            throw new IllegalArgumentException("rate");
        }
        return net + net * rate / 100;
    }

    public String size() {
        return net > 100 ? "large" : "small";
    }
}
