class Calc #@+
  def add(a, b) #@+
    a + b #@+
  end

  def sign(x) #@+
    if x < 0 #@+
      -1 #@+
    else
      1 #@-
    end
  end

  def unused #@+
    :never #@-
  end
end
